"""Cross-platform backend bridge, plugin loader, task validator, and device discovery."""

from __future__ import annotations

import importlib
import json
import os
import platform
import subprocess
import sys
import threading
import tempfile
from pathlib import Path
from typing import Any, Callable

ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent)
LEGACY_CONFIG_DIR = ROOT / "configs"
CONFIG_DIR = Path(os.environ.get("ASE_CONFIG_DIR") or LEGACY_CONFIG_DIR / "local").resolve()
TASKS_DIR = ROOT / "tasks"
PLUGINS_DIR = ROOT / "plugins"
RESOURCE_IMAGES_DIR = ROOT / "resource" / "images"

# On Windows, allow user to pass OpenCV DLL directory via environment variable instead of hardcoded paths.
if platform.system() == "Windows":
    for env_key in ("OPENCV_BIN_DIR", "ASE_DLL_DIRS"):
        raw = os.environ.get(env_key, "")
        for part in raw.split(os.pathsep):
            part = part.strip()
            if part and Path(part).exists():
                os.add_dll_directory(part)

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import autoscript_engine as engine
except ImportError:
    engine = None


_LOADED_PLUGIN_MODULES: dict[str, Any] = {}


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def discover_plugins() -> list[dict[str, Any]]:
    """Return metadata for all discovered plugins/*/plugin.py files."""
    found: list[dict[str, Any]] = []
    if not PLUGINS_DIR.exists():
        return found
    for plugin_file in sorted(PLUGINS_DIR.glob("*/plugin.py")):
        plugin_name = plugin_file.parent.name
        module_name = f"plugins.{plugin_name}.plugin"
        found.append(
            {
                "name": plugin_name,
                "module": module_name,
                "path": str(plugin_file),
                "loaded": module_name in _LOADED_PLUGIN_MODULES,
            }
        )
    return found


def load_plugins() -> list[str]:
    """Auto-discover and register all plugins/*/plugin.py modules."""
    loaded: list[str] = []
    if engine is None or not PLUGINS_DIR.exists():
        return loaded

    for plugin_file in sorted(PLUGINS_DIR.glob("*/plugin.py")):
        plugin_name = plugin_file.parent.name
        module_name = f"plugins.{plugin_name}.plugin"
        try:
            mod = importlib.import_module(module_name)
            _LOADED_PLUGIN_MODULES[module_name] = mod
            register_fn = getattr(mod, "register", None)
            if callable(register_fn):
                register_fn(engine)
                loaded.append(plugin_name)
        except Exception as exc:
            sys.stderr.write(f"[plugin] Failed to load {module_name}: {exc}\n")
    return loaded


def reload_plugins_detailed() -> tuple[list[str], list[str]]:
    """Reload already-loaded plugins via importlib.reload and import any new plugins."""
    loaded: list[str] = []
    errors: list[str] = []
    if engine is None:
        return loaded, ["autoscript_engine 扩展未加载，无法注册插件"]
    if not PLUGINS_DIR.exists():
        return loaded, []

    importlib.invalidate_caches()
    for plugin_file in sorted(PLUGINS_DIR.glob("*/plugin.py")):
        plugin_name = plugin_file.parent.name
        module_name = f"plugins.{plugin_name}.plugin"
        try:
            if module_name in _LOADED_PLUGIN_MODULES:
                mod = importlib.reload(_LOADED_PLUGIN_MODULES[module_name])
            elif module_name in sys.modules:
                mod = importlib.reload(sys.modules[module_name])
            else:
                mod = importlib.import_module(module_name)
            _LOADED_PLUGIN_MODULES[module_name] = mod
            register_fn = getattr(mod, "register", None)
            if callable(register_fn):
                register_fn(engine)
                loaded.append(plugin_name)
            else:
                errors.append(f"{plugin_name}: 缺少 register(engine) 函数")
        except Exception as exc:
            msg = f"{plugin_name}: {exc}"
            errors.append(msg)
            sys.stderr.write(f"[plugin] Failed to reload {module_name}: {exc}\n")
    return loaded, errors


def reload_plugins() -> list[str]:
    """Reload all plugins using importlib.reload and re-call register(engine)."""
    loaded, _ = reload_plugins_detailed()
    return loaded


def list_registered_actions() -> list[str]:
    if engine is not None and hasattr(engine, "list_actions"):
        try:
            return sorted(str(x) for x in engine.list_actions())
        except Exception:
            return []
    return []


def list_registered_recognizers() -> list[str]:
    if engine is not None and hasattr(engine, "list_recognizers"):
        try:
            return sorted(str(x) for x in engine.list_recognizers())
        except Exception:
            return []
    return []


def supported_backends() -> list[str]:
    if engine is not None and hasattr(engine, "supported_backends"):
        return list(engine.supported_backends())
    if platform.system() == "Windows":
        return ["wgc", "gdi", "adb"]
    return ["x11", "adb"]


def list_window_devices(target_child_class: str = "") -> list[dict[str, Any]]:
    if engine is not None and hasattr(engine, "list_windows"):
        return list(engine.list_windows(target_child_class))
    return []


def list_adb_devices(adb_path: str = "adb") -> list[dict[str, Any]]:
    try:
        out = subprocess.check_output(
            [adb_path or "adb", "devices"],
            cwd=ROOT,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=4,
        )
    except Exception:
        return []

    devices: list[dict[str, Any]] = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serial = parts[0]
            devices.append({"type": "adb", "serial": serial, "title": f"ADB {serial}"})
    return devices


def adb_screenshot_png(adb_path: str, serial: str) -> bytes | None:
    cmd = [adb_path or "adb"]
    if serial:
        cmd += ["-s", serial]
    cmd += ["exec-out", "screencap", "-p"]
    try:
        data = subprocess.check_output(cmd, cwd=ROOT, timeout=5)
    except Exception:
        return None
    return data if data.startswith(b"\x89PNG") else None


def test_step(
    config_path: Path | str,
    step_dict: dict[str, Any],
    vars_dict: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke C++ engine.test_step(...) if available, with graceful fallback."""
    if engine is None:
        return {"ok": False, "error": "未找到已编译的 autoscript_engine 扩展模块"}
    if not hasattr(engine, "test_step"):
        return {"ok": False, "error": "当前 C++ 引擎模块暂不支持 test_step（请重新编译扩展）"}

    cfg = str(config_path)
    variables = dict(vars_dict) if isinstance(vars_dict, dict) else {}
    try:
        res = engine.test_step(cfg, step_dict, variables)
    except TypeError:
        try:
            res = engine.test_step(cfg, step_dict)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    if isinstance(res, dict):
        return res
    if isinstance(res, bool):
        return {"ok": res}
    return {"ok": bool(res), "result": res}


def _fallback_validate_task(path: Path) -> tuple[bool, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not path.exists():
        return False, [f"任务文件不存在: {path}"], warnings

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"JSON 解析失败: {exc}"], warnings

    if not isinstance(data, dict):
        return False, ["任务文件根节点必须是 JSON 对象"], warnings

    steps = data.get("steps")
    if not isinstance(steps, dict) or not steps:
        errors.append("缺少有效的 steps 字段（非空对象）")
        return False, errors, warnings

    entry = data.get("entry")
    if not entry or not isinstance(entry, str):
        errors.append("缺少有效的 entry 入口步骤名")
    elif entry not in steps:
        errors.append(f"入口步骤 '{entry}' 不在 steps 中")

    for step_id, step in steps.items():
        if not isinstance(step, dict):
            errors.append(f"步骤 '{step_id}' 必须是 JSON 对象")
            continue

        for branch_key in ("next", "onError", "onFailure"):
            targets = step.get(branch_key)
            if isinstance(targets, str) and targets:
                targets = [targets]
            if isinstance(targets, list):
                for target in targets:
                    if isinstance(target, str) and target and target not in steps:
                        errors.append(f"步骤 '{step_id}' 的 {branch_key} 引用了不存在的步骤 '{target}'")

        rec = step.get("recognizer")
        if isinstance(rec, dict):
            tpl = rec.get("template")
            if isinstance(tpl, str) and tpl.strip():
                tpl_path = Path(tpl)
                if not tpl_path.is_absolute():
                    tpl_path = ROOT / tpl_path
                if not tpl_path.exists():
                    warnings.append(f"步骤 '{step_id}' 模板图片未找到: {tpl}")

    return len(errors) == 0, errors, warnings


def validate_task(task_path: Path | str) -> tuple[bool, list[str], list[str]]:
    """Validate a task JSON file using tools.validate_tasks if available, else built-in checks.

    Returns (ok, errors, warnings).
    """
    path = Path(task_path)
    try:
        from tools.validate_tasks import validate_task_file  # type: ignore[import-not-found]
    except Exception:
        return _fallback_validate_task(path)

    try:
        res = validate_task_file(path)
    except Exception as exc:
        return False, [f"校验器异常: {exc}"], []

    # Normalize flexible return shapes from validate_task_file
    if isinstance(res, tuple):
        if len(res) == 3 and isinstance(res[0], bool):
            return res[0], [str(x) for x in res[1]], [str(x) for x in res[2]]
        if len(res) == 2:
            errs = [str(x) for x in (res[0] or [])]
            warns = [str(x) for x in (res[1] or [])]
            return len(errs) == 0, errs, warns
    if isinstance(res, dict):
        errs = [str(x) for x in res.get("errors", [])]
        warns = [str(x) for x in res.get("warnings", [])]
        ok = bool(res.get("ok", len(errs) == 0))
        return ok, errs, warns
    if isinstance(res, list):
        errs = []
        warns = []
        for item in res:
            if isinstance(item, dict):
                lvl = str(item.get("level", "error")).lower()
                msg = str(item.get("message", item))
                if lvl.startswith("warn"):
                    warns.append(msg)
                else:
                    errs.append(msg)
            else:
                text = str(item)
                if text.lower().startswith("warn"):
                    warns.append(text)
                else:
                    errs.append(text)
        return len(errs) == 0, errs, warns
    if hasattr(res, "errors"):
        errs = [str(x) for x in getattr(res, "errors", [])]
        warns = [str(x) for x in getattr(res, "warnings", [])]
        return len(errs) == 0, errs, warns
    return bool(res), [], []


class TaskBridge:
    """Runs C++ TaskEngine workflows in a background thread per instance."""

    def __init__(
        self,
        config_path: Path,
        on_log: Callable[[str], None],
        on_exit: Callable[[bool], None],
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config_path = config_path
        self.on_log = on_log
        self.on_exit = on_exit
        self.on_event = on_event
        self._worker: threading.Thread | None = None
        self._running = False
        self._paused = False

    def is_running(self) -> bool:
        return self._running and self._worker is not None and self._worker.is_alive()

    def is_paused(self) -> bool:
        if not self.is_running():
            return False
        if engine is not None and hasattr(engine, "is_task_paused"):
            try:
                return bool(engine.is_task_paused(str(self.config_path)))
            except Exception:
                pass
        return self._paused

    def supports_pause(self) -> bool:
        return (
            engine is not None
            and hasattr(engine, "pause_task")
            and hasattr(engine, "resume_task")
        )

    def start(self, task_file: Path, entry: str = "", *, debug: bool = False) -> None:
        if self.is_running():
            raise RuntimeError("当前实例已有任务正在运行")
        if engine is None:
            raise RuntimeError(
                "未找到已编译的 autoscript_engine 扩展模块。\n"
                "请先使用 CMake 编译项目（需安装 Python 开发头文件与 pybind11）。"
            )

        entry_str = entry if isinstance(entry, str) else ""
        if hasattr(engine, "prepare_task"):
            engine.prepare_task(str(self.config_path))
        self._running = True
        self._paused = False
        self._worker = threading.Thread(
            target=self._run,
            args=(str(task_file), str(self.config_path), entry_str, debug),
            daemon=True,
        )
        self._worker.start()

    def _emit_event(self, payload: Any) -> None:
        if self.on_event is None:
            return
        try:
            event_dict = dict(payload) if isinstance(payload, dict) else {"raw": payload}
            self.on_event(event_dict)
        except Exception:
            pass

    def _run(self, task_file: str, config_path: str, entry: str, debug: bool = False) -> None:
        ok = False
        has_event_cb = engine is not None and hasattr(engine, "set_event_callback")
        if has_event_cb and self.on_event is not None:
            try:
                engine.set_event_callback(config_path, self._emit_event)
            except Exception:
                has_event_cb = False
        try:
            kwargs = {"reset_stop": False} if hasattr(engine, "prepare_task") else {}
            if debug:
                if not hasattr(engine, "step_task"):
                    raise RuntimeError("请重新编译引擎后使用调试功能")
                task = json.loads(Path(task_file).read_text(encoding="utf-8"))
                kwargs.update(breakpoints=task.get("breakpoints", []), pause_on_entry=True)
            ok = bool(engine.run_task(task_file, config_path, entry, self.on_log, **kwargs))
        except Exception as exc:
            self.on_log(f"[ERROR] 引擎异常: {exc}")
        finally:
            if has_event_cb:
                try:
                    if hasattr(engine, "clear_event_callback"):
                        engine.clear_event_callback(config_path)
                    else:
                        engine.set_event_callback(config_path, None)
                except Exception:
                    pass
            self._running = False
            self._paused = False
            self.on_exit(ok)

    def pause(self) -> bool:
        if not self.is_running():
            return False
        if engine is not None and hasattr(engine, "pause_task"):
            try:
                engine.pause_task(str(self.config_path))
                self._paused = True
                self.on_log("[INFO] 已发送暂停信号")
                return True
            except Exception as exc:
                self.on_log(f"[WARN] 暂停失败: {exc}")
                return False
        self.on_log("[WARN] 当前 C++ 引擎模块暂不支持暂停/恢复（请重新编译扩展）")
        return False

    def step_once(self) -> bool:
        if self.is_running() and hasattr(engine, "step_task") and engine.step_task(str(self.config_path)):
            self._paused = False
            return True
        return False

    def resume(self) -> bool:
        if not self.is_running():
            return False
        if engine is not None and hasattr(engine, "resume_task"):
            try:
                engine.resume_task(str(self.config_path))
                self._paused = False
                self.on_log("[INFO] 已恢复任务执行")
                return True
            except Exception as exc:
                self.on_log(f"[WARN] 恢复失败: {exc}")
                return False
        self._paused = False
        return False

    def join(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._worker.join()

    def stop(self) -> None:
        self._paused = False
        if engine is not None:
            engine.request_stop(str(self.config_path))
        self.on_log("[INFO] 已发送停止信号")
