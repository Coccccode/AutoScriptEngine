"""Per-instance state container and config auto-discovery for multi-instance UI."""

from __future__ import annotations

import copy
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from ui.backend import CONFIG_DIR, LEGACY_CONFIG_DIR, TaskBridge, load_json, save_json
from ui.humanization import validate_humanization
from ui.scheduler import DEFAULT_SCHEDULE_CONFIG, normalize_schedule


DEFAULT_CONFIG_TEMPLATE: dict[str, Any] = {
    "instanceName": "实例1",
    "controlMode": "adb",
    "captureBackend": "auto",
    "inputMode": "send_message",
    "windowName": "",
    "targetWindowName": "",
    "adbPath": "adb",
    "deviceSerial": "",
    "adbPersistentShell": True,
    "device": None,
    "ocr": {
        "backend": "auto",
        "host": "127.0.0.1",
        "port": 8888,
        "timeoutMs": 10000,
        "executable": "",
        "config": "config_chinese.txt",
        "autoStart": True,
    },
    "baseWidth": 1280,
    "captureFps": 30,
    "debugSaveScreenshots": False,
    "saveFailureSnapshots": True,
    "humanizeInput": True,
    "artifactsDir": "artifacts",
    "taskFile": "self_check.json",
    "runTaskName": "",
    "playlist": [],
    "playlistRepeat": 1,
    "schedule": dict(DEFAULT_SCHEDULE_CONFIG),
}

_INSTANCE_FILE_RE = re.compile(r"^config_instance_(\d+)\.json$")


@dataclass
class InstanceState:
    name: str
    config_path: Path
    bridge: TaskBridge
    config: dict[str, Any] = field(default_factory=dict)
    device: dict[str, Any] | None = None
    selected_candidate: str = ""
    preview_running: bool = False
    preview_generation: int = 0
    preview_busy: bool = False
    preview_image: bytes | None = None
    task_file: str = ""
    task_data: dict[str, Any] = field(default_factory=dict)
    started_at: datetime | None = None
    paused: bool = False
    current_step: str = ""
    last_event: dict[str, Any] = field(default_factory=dict)
    playlist: list[str] = field(default_factory=list)
    playlist_repeat: int = 1
    schedule: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SCHEDULE_CONFIG))
    step_statuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    overlays: list[dict[str, Any]] = field(default_factory=list)
    capture_lock: threading.Lock = field(default_factory=threading.Lock)

    _saved_text: str | None = field(default=None, init=False, repr=False)

    def load_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            base = copy.deepcopy(DEFAULT_CONFIG_TEMPLATE)
            base["instanceName"] = self.name
            save_json(self.config_path, base)
        text = self.config_path.read_text(encoding="utf-8")
        loaded = json.loads(text)
        if not isinstance(loaded, dict):
            raise ValueError("实例配置必须是 JSON 对象")
        validate_humanization(loaded)
        legacy = "controlType" in loaded
        mode = loaded.pop("controlType", loaded.get("controlMode"))
        if legacy and type(mode) is int and mode in (0, 1):
            mode = ("adb", "window")[mode]
        if mode not in ("adb", "ADB", "window", "WINDOW"):
            raise ValueError("controlMode 缺失或无效")
        loaded["controlMode"] = mode.lower()
        if loaded["controlMode"] == "window" and loaded.get("captureBackend") == "adb":
            raise ValueError("窗口模式不能使用 ADB 后端")
        for key in ("ocr", "schedule"):
            if key in loaded and not isinstance(loaded[key], dict):
                raise ValueError(f"{key} 必须是 JSON 对象")
        if loaded.get("ocr", {}).get("backend", "auto") not in ("auto", "native", "tcp"):
            raise ValueError("ocr.backend 必须为 auto、native 或 tcp")
        timeout = loaded.get("ocr", {}).get("timeoutMs", 10000)
        if type(timeout) is not int or not 100 <= timeout <= 120000:
            raise ValueError("ocr.timeoutMs 必须为 100 到 120000 之间的整数")
        schedule = loaded.get("schedule", {})
        if type(schedule.get("enabled", False)) is not bool:
            raise ValueError("schedule.enabled 必须为布尔值")
        if schedule.get("enabled") and any(
            schedule[k] != v for k, v in normalize_schedule(schedule).items() if k in schedule
        ):
            raise ValueError("定时配置无效，请检查模式、时间和间隔")
        self._saved_text = text
        merged = copy.deepcopy(DEFAULT_CONFIG_TEMPLATE)
        merged.update(loaded)

        # Deep-merge nested blocks so partial configs never drop required keys
        ocr_merged = dict(DEFAULT_CONFIG_TEMPLATE["ocr"])
        if isinstance(loaded.get("ocr"), dict):
            ocr_merged.update(loaded["ocr"])
        merged["ocr"] = ocr_merged

        schedule_merged = normalize_schedule(loaded.get("schedule"))
        merged["schedule"] = schedule_merged

        merged["instanceName"] = self.name
        self.config = merged

        dev = merged.get("device")
        self.device = dev if isinstance(dev, dict) else None
        self.task_file = str(merged.get("taskFile") or "start.json")

        raw_playlist = merged.get("playlist")
        self.playlist = [str(x) for x in raw_playlist if str(x).strip()] if isinstance(raw_playlist, list) else []
        try:
            self.playlist_repeat = max(1, int(merged.get("playlistRepeat", 1)))
        except (TypeError, ValueError):
            self.playlist_repeat = 1
        self.schedule = schedule_merged
        return self.config

    def save_config(self) -> None:
        self.config["instanceName"] = self.name
        self.config["device"] = self.device
        self.config["taskFile"] = self.task_file
        self.config["playlist"] = list(self.playlist)
        self.config["playlistRepeat"] = max(1, int(self.playlist_repeat))
        self.config["schedule"] = normalize_schedule(self.schedule)
        if self._saved_text is None or self.config_path.read_text(encoding="utf-8") != self._saved_text:
            raise ValueError(f"配置已被外部修改，已阻止覆盖，请重新加载 {self.config_path}")
        text = json.dumps(self.config, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if self._saved_text != text:
            save_json(self.config_path.with_suffix(".json.bak"), json.loads(self._saved_text))
            save_json(self.config_path, self.config)
            self._saved_text = text

    def rename(self, new_name: str) -> None:
        cleaned = new_name.strip()
        if not cleaned:
            raise ValueError("实例名称不能为空")
        self.name = cleaned
        self.save_config()

    def delete_config_file(self) -> bool:
        try:
            if self.config_path.exists():
                self.config_path.unlink()
            return True
        except OSError:
            return False

    @staticmethod
    def config_path_for(index: int, config_dir: Path | None = None) -> Path:
        base_dir = config_dir or CONFIG_DIR
        if index == 1:
            return base_dir / "config.json"
        return base_dir / f"config_instance_{index}.json"

    @staticmethod
    def next_config_path(existing_paths: Iterable[Path], config_dir: Path | None = None) -> Path:
        base_dir = config_dir or CONFIG_DIR
        used = {Path(p).resolve() for p in existing_paths}
        idx = 1
        while True:
            candidate = InstanceState.config_path_for(idx, base_dir)
            if candidate.resolve() not in used and not candidate.exists():
                return candidate
            idx += 1

    @staticmethod
    def discover_all(config_dir: Path | None = None) -> list[tuple[str, Path]]:
        """Only the default location imports legacy profiles, once and without overwriting."""
        if config_dir is None and CONFIG_DIR == LEGACY_CONFIG_DIR / "local":
            marker = CONFIG_DIR / ".initialized"
            if not marker.exists():
                CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
                for src in [LEGACY_CONFIG_DIR / "config.json", *LEGACY_CONFIG_DIR.glob("config_instance_*.json")]:
                    dest = CONFIG_DIR / src.name
                    if not src.is_file() or dest.exists():
                        continue
                    # Preserve invalid files for the normal load error dialog.
                    raw = src.read_bytes()
                    try:
                        with dest.open("xb") as output:
                            output.write(raw)
                    except FileExistsError:
                        continue
                marker.touch()
        base_dir = config_dir or CONFIG_DIR
        discovered_paths: list[Path] = []

        primary = base_dir / "config.json"
        if primary.exists():
            discovered_paths.append(primary)

        if base_dir.exists():
            extras: list[tuple[int, str, Path]] = []
            for path in base_dir.glob("config_instance_*.json"):
                m = _INSTANCE_FILE_RE.match(path.name)
                if m:
                    extras.append((int(m.group(1)), path.name, path))
                else:
                    extras.append((10**9, path.name, path))
            extras.sort(key=lambda item: (item[0], item[1]))
            discovered_paths.extend(item[2] for item in extras)

        if not discovered_paths:
            return [("实例1", primary)]

        results: list[tuple[str, Path]] = []
        used_names: set[str] = set()
        for idx, path in enumerate(discovered_paths, start=1):
            raw = load_json(path, {})
            default_name = f"实例{idx}"
            if isinstance(raw, dict):
                name = str(raw.get("instanceName") or "").strip() or default_name
            else:
                name = default_name

            unique_name = name
            suffix = 2
            while unique_name in used_names:
                unique_name = f"{name} ({suffix})"
                suffix += 1
            used_names.add(unique_name)
            results.append((unique_name, path))

        return results
