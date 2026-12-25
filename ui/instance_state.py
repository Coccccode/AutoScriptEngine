"""Per-instance state container for multi-instance UI."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ui.backend import CONFIG_DIR, TaskBridge, load_json, save_json


DEFAULT_CONFIG_TEMPLATE: dict[str, Any] = {
    "instanceName": "Instance 1",
    "controlMode": "adb",
    "captureBackend": "auto",
    "windowName": "",
    "targetWindowName": "",
    "adbPath": "adb",
    "deviceSerial": "",
    "device": None,
    "ocr": {
        "host": "127.0.0.1",
        "port": 8888,
        "executable": "",
        "config": "config_chinese.txt",
        "autoStart": True,
    },
    "baseWidth": 1280,
    "captureFps": 30,
    "debugSaveScreenshots": False,
    "artifactsDir": "artifacts",
    "taskFile": "start.json",
    "runTaskName": "",
}


@dataclass
class InstanceState:
    name: str
    config_path: Path
    bridge: TaskBridge
    config: dict[str, Any] = field(default_factory=dict)
    device: dict[str, Any] | None = None
    selected_candidate: str = ""
    preview_running: bool = False
    preview_busy: bool = False
    preview_image: bytes | None = None
    task_file: str = ""
    task_data: dict[str, Any] = field(default_factory=dict)
    started_at: datetime | None = None
    capture_lock: threading.Lock = field(default_factory=threading.Lock)

    def load_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            base = dict(DEFAULT_CONFIG_TEMPLATE)
            base["instanceName"] = self.name
            save_json(self.config_path, base)
        loaded = load_json(self.config_path, {})
        if not isinstance(loaded, dict):
            loaded = {}
        merged = dict(DEFAULT_CONFIG_TEMPLATE)
        merged.update(loaded)
        merged["instanceName"] = self.name
        self.config = merged
        dev = merged.get("device")
        self.device = dev if isinstance(dev, dict) else None
        self.task_file = str(merged.get("taskFile") or "start.json")
        return self.config

    def save_config(self) -> None:
        self.config["instanceName"] = self.name
        self.config["device"] = self.device
        self.config["taskFile"] = self.task_file
        save_json(self.config_path, self.config)

    @staticmethod
    def config_path_for(index: int) -> Path:
        if index == 1:
            return CONFIG_DIR / "config.json"
        return CONFIG_DIR / f"config_instance_{index}.json"
