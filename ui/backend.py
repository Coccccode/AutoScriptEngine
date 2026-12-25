"""Cross-platform backend bridge, plugin loader, and device discovery."""

from __future__ import annotations

import importlib
import json
import os
import platform
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "configs"
TASKS_DIR = ROOT / "tasks"
PLUGINS_DIR = ROOT / "plugins"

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


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
            register_fn = getattr(mod, "register", None)
            if callable(register_fn):
                register_fn(engine)
                loaded.append(plugin_name)
        except Exception as exc:
            sys.stderr.write(f"[plugin] Failed to load {module_name}: {exc}\n")
    return loaded


def supported_backends() -> list[str]:
    if engine is not None:
        return list(engine.supported_backends())
    if platform.system() == "Windows":
        return ["wgc", "gdi", "adb"]
    return ["x11", "adb"]


def list_window_devices(target_child_class: str = "") -> list[dict[str, Any]]:
    if engine is not None:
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


class TaskBridge:
    """Runs C++ TaskEngine workflows in a background thread per instance."""

    def __init__(
        self,
        config_path: Path,
        on_log: Callable[[str], None],
        on_exit: Callable[[bool], None],
    ) -> None:
        self.config_path = config_path
        self.on_log = on_log
        self.on_exit = on_exit
        self._worker: threading.Thread | None = None
        self._running = False

    def is_running(self) -> bool:
        return self._running and self._worker is not None and self._worker.is_alive()

    def start(self, task_file: Path, entry: str = "") -> None:
        if self.is_running():
            raise RuntimeError("当前实例已有任务正在运行")
        if engine is None:
            raise RuntimeError(
                "未找到已编译的 autoscript_engine 扩展模块。\n"
                "请先使用 CMake 编译项目（需安装 Python 开发头文件与 pybind11）。"
            )

        self._running = True
        self._worker = threading.Thread(
            target=self._run,
            args=(str(task_file), str(self.config_path), entry),
            daemon=True,
        )
        self._worker.start()

    def _run(self, task_file: str, config_path: str, entry: str) -> None:
        ok = False
        try:
            ok = bool(engine.run_task(task_file, config_path, entry, self.on_log))
        except Exception as exc:
            self.on_log(f"[ERROR] 引擎异常: {exc}")
        finally:
            self._running = False
            self.on_exit(ok)

    def stop(self) -> None:
        if engine is not None:
            engine.request_stop(str(self.config_path))
        self.on_log("[INFO] 已发送停止信号")
