"""Task playlist runner and lightweight QTimer-based per-instance scheduler."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from ui.backend import TASKS_DIR, TaskBridge


DEFAULT_SCHEDULE_CONFIG: dict[str, Any] = {
    "enabled": False,
    "mode": "daily",  # "daily" | "interval"
    "dailyTime": "08:00",  # HH:MM
    "intervalMinutes": 60,
    "usePlaylist": True,
}


def normalize_schedule(raw: Any) -> dict[str, Any]:
    """Return a clean schedule dictionary with all expected keys."""
    cfg = dict(DEFAULT_SCHEDULE_CONFIG)
    if isinstance(raw, dict):
        cfg["enabled"] = bool(raw.get("enabled", cfg["enabled"]))
        mode = str(raw.get("mode", cfg["mode"])).lower()
        cfg["mode"] = mode if mode in ("daily", "interval") else "daily"
        daily = str(raw.get("dailyTime", cfg["dailyTime"])).strip()
        if len(daily) == 5 and daily[2] == ":" and daily[:2].isdigit() and daily[3:].isdigit():
            h, m = int(daily[:2]), int(daily[3:])
            if 0 <= h <= 23 and 0 <= m <= 59:
                cfg["dailyTime"] = f"{h:02d}:{m:02d}"
        try:
            interval = int(raw.get("intervalMinutes", cfg["intervalMinutes"]))
        except (TypeError, ValueError):
            interval = 60
        cfg["intervalMinutes"] = max(1, min(1440, interval))
        cfg["usePlaylist"] = bool(raw.get("usePlaylist", cfg["usePlaylist"]))
    return cfg


@dataclass
class _PlaylistJob:
    instance_name: str
    bridge: TaskBridge
    tasks: list[str]
    repeat_count: int = 1
    current_round: int = 1
    current_index: int = 0
    stopped: bool = False
    before_start_task: Callable[[str], None] | None = None


class TaskPlaylistRunner(QObject):
    """Runs an ordered list of task JSON files sequentially on an instance's TaskBridge."""

    started = Signal(str, list, int)  # instance_name, tasks, repeat_count
    task_advanced = Signal(str, str, int, int, int, int)  # instance, task, idx, total, round, repeats
    finished = Signal(str, bool, str)  # instance_name, ok, message
    log_message = Signal(str, str)  # instance_name, message

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._jobs: dict[str, _PlaylistJob] = {}

    def is_running(self, instance_name: str) -> bool:
        return instance_name in self._jobs

    def status_text(self, instance_name: str) -> str:
        job = self._jobs.get(instance_name)
        if job is None:
            return ""
        total = len(job.tasks)
        idx = min(job.current_index + 1, total)
        return f"队列 {idx}/{total} (第 {job.current_round}/{job.repeat_count} 轮)"

    def rename_instance(self, old_name: str, new_name: str) -> None:
        job = self._jobs.pop(old_name, None)
        if job is not None:
            job.instance_name = new_name
            self._jobs[new_name] = job

    def start(
        self,
        instance_name: str,
        bridge: TaskBridge,
        tasks: list[str],
        repeat_count: int = 1,
        before_start_task: Callable[[str], None] | None = None,
    ) -> None:
        cleaned = [str(t).strip() for t in tasks if str(t).strip()]
        if not cleaned:
            raise ValueError("任务队列为空，请先添加至少一个任务文件")
        if instance_name in self._jobs or bridge.is_running():
            raise RuntimeError("当前实例已有任务或队列正在运行")

        repeats = max(1, int(repeat_count))
        job = _PlaylistJob(
            instance_name=instance_name,
            bridge=bridge,
            tasks=cleaned,
            repeat_count=repeats,
            current_round=1,
            current_index=0,
            before_start_task=before_start_task,
        )
        self._jobs[instance_name] = job
        self.started.emit(instance_name, list(cleaned), repeats)
        self.log_message.emit(
            instance_name,
            f"[INFO] 启动任务队列: {len(cleaned)} 个任务 × {repeats} 轮",
        )
        self._launch_current(instance_name)

    def _launch_current(self, instance_name: str) -> None:
        job = self._jobs.get(instance_name)
        if job is None or job.stopped:
            self._jobs.pop(instance_name, None)
            return

        task_name = job.tasks[job.current_index]
        task_path = TASKS_DIR / task_name
        if not task_path.exists():
            self._jobs.pop(instance_name, None)
            msg = f"队列任务文件不存在: {task_name}"
            self.log_message.emit(instance_name, f"[ERROR] {msg}")
            self.finished.emit(instance_name, False, msg)
            return

        if callable(job.before_start_task):
            try:
                job.before_start_task(task_name)
            except Exception as exc:
                self._jobs.pop(instance_name, None)
                self.finished.emit(instance_name, False, f"队列准备失败: {exc}")
                return

        self.task_advanced.emit(
            instance_name,
            task_name,
            job.current_index + 1,
            len(job.tasks),
            job.current_round,
            job.repeat_count,
        )
        self.log_message.emit(
            instance_name,
            f"[INFO] 队列进度 [{job.current_index + 1}/{len(job.tasks)}] "
            f"(第 {job.current_round}/{job.repeat_count} 轮): {task_name}",
        )
        try:
            job.bridge.start(task_path)
        except Exception as exc:
            self._jobs.pop(instance_name, None)
            msg = f"队列启动任务 {task_name} 失败: {exc}"
            self.log_message.emit(instance_name, f"[ERROR] {msg}")
            self.finished.emit(instance_name, False, msg)

    def on_task_exited(self, instance_name: str, ok: bool) -> bool:
        """Advance playlist when a task finishes. Returns True if owned by playlist runner."""
        job = self._jobs.get(instance_name)
        if job is None:
            return False

        if job.stopped or not ok:
            self._jobs.pop(instance_name, None)
            reason = "队列已被用户停止" if job.stopped else "队列因任务失败/停止而中止"
            self.log_message.emit(instance_name, f"[WARN] {reason}")
            self.finished.emit(instance_name, False, reason)
            return True

        job.current_index += 1
        if job.current_index >= len(job.tasks):
            job.current_index = 0
            job.current_round += 1
            if job.current_round > job.repeat_count:
                self._jobs.pop(instance_name, None)
                msg = f"任务队列全部完成（共 {job.repeat_count} 轮）"
                self.log_message.emit(instance_name, f"[INFO] {msg}")
                self.finished.emit(instance_name, True, msg)
                return True

        def advance() -> None:
            # Follow renames, but never advance a new job reusing the same name.
            if self._jobs.get(job.instance_name) is job and not job.stopped:
                self._launch_current(job.instance_name)

        QTimer.singleShot(250, advance)
        return True

    def stop(self, instance_name: str) -> None:
        job = self._jobs.get(instance_name)
        if job is not None:
            job.stopped = True
            if job.bridge.is_running():
                job.bridge.stop()
            else:
                self._jobs.pop(instance_name, None)
                self.finished.emit(instance_name, False, "队列已停止")

    def stop_all(self) -> None:
        for name in list(self._jobs.keys()):
            self.stop(name)


class ScheduleManager(QObject):
    """Lightweight QTimer-based scheduler supporting daily HH:MM and N-minute interval triggers."""

    trigger_due = Signal(str, dict)  # instance_name, schedule_cfg
    log_message = Signal(str, str)  # instance_name, message

    def __init__(self, check_interval_ms: int = 10_000, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._schedules: dict[str, dict[str, Any]] = {}
        self._last_daily_slot: dict[str, str] = {}
        self._last_interval_ts: dict[str, float] = {}

        self._timer = QTimer(self)
        self._timer.setInterval(max(1000, int(check_interval_ms)))
        self._timer.timeout.connect(self._on_tick)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def set_schedule(self, instance_name: str, schedule: dict[str, Any]) -> None:
        cfg = normalize_schedule(schedule)
        prev = self._schedules.get(instance_name)
        self._schedules[instance_name] = cfg
        if cfg["enabled"]:
            if prev is None or not prev.get("enabled") or prev.get("mode") != cfg["mode"]:
                self._last_interval_ts[instance_name] = time.monotonic()
        else:
            self._last_interval_ts.pop(instance_name, None)
            self._last_daily_slot.pop(instance_name, None)

    def remove_instance(self, instance_name: str) -> None:
        self._schedules.pop(instance_name, None)
        self._last_daily_slot.pop(instance_name, None)
        self._last_interval_ts.pop(instance_name, None)

    def rename_instance(self, old_name: str, new_name: str) -> None:
        if old_name in self._schedules:
            self._schedules[new_name] = self._schedules.pop(old_name)
        if old_name in self._last_daily_slot:
            self._last_daily_slot[new_name] = self._last_daily_slot.pop(old_name)
        if old_name in self._last_interval_ts:
            self._last_interval_ts[new_name] = self._last_interval_ts.pop(old_name)

    def summary(self, instance_name: str) -> str:
        cfg = self._schedules.get(instance_name)
        if not cfg or not cfg.get("enabled"):
            return "未启用定时"
        if cfg["mode"] == "daily":
            return f"每日 {cfg['dailyTime']}"
        return f"每 {cfg['intervalMinutes']} 分钟"

    def _on_tick(self) -> None:
        self.check_now()

    def check_now(self, now: datetime | None = None, monotonic_now: float | None = None) -> list[str]:
        """Evaluate all schedules and emit `trigger_due` for any due instances."""
        cur_dt = now or datetime.now()
        cur_mono = time.monotonic() if monotonic_now is None else monotonic_now
        cur_hm = cur_dt.strftime("%H:%M")
        cur_slot = cur_dt.strftime("%Y-%m-%d %H:%M")

        triggered: list[str] = []
        for name, cfg in list(self._schedules.items()):
            if not cfg.get("enabled"):
                continue

            mode = cfg.get("mode", "daily")
            if mode == "daily":
                if cur_hm == cfg.get("dailyTime") and self._last_daily_slot.get(name) != cur_slot:
                    self._last_daily_slot[name] = cur_slot
                    triggered.append(name)
                    self.log_message.emit(name, f"[INFO] 触发每日定时任务 ({cfg['dailyTime']})")
                    self.trigger_due.emit(name, dict(cfg))
            elif mode == "interval":
                interval_sec = max(60, int(cfg.get("intervalMinutes", 60)) * 60)
                last_ts = self._last_interval_ts.get(name)
                if last_ts is None:
                    self._last_interval_ts[name] = cur_mono
                elif cur_mono - last_ts >= interval_sec:
                    self._last_interval_ts[name] = cur_mono
                    triggered.append(name)
                    self.log_message.emit(
                        name,
                        f"[INFO] 触发间隔定时任务 (每 {cfg['intervalMinutes']} 分钟)",
                    )
                    self.trigger_due.emit(name, dict(cfg))

        return triggered
