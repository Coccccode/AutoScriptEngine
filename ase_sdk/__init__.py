"""Build, validate and replay AutoScriptEngine workflows without a Qt dependency."""
from __future__ import annotations

import json
import os
import sys
from functools import lru_cache
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable

from tools.validate_tasks import merge_project, validate_task_data

Spec = dict[str, Any] | str
PathLike = str | Path


_dll_handles = []


@lru_cache(maxsize=1)
def native_engine():
    """Load the native module lazily, also supporting Windows CMake builds."""
    if os.name == "nt":
        for key in ("OPENCV_BIN_DIR", "ASE_DLL_DIRS"):
            for folder in os.environ.get(key, "").split(os.pathsep):
                if folder and Path(folder).is_dir():
                    _dll_handles.append(os.add_dll_directory(str(Path(folder).resolve())))
        release = Path(__file__).resolve().parents[1] / "Release"
        if release.is_dir() and str(release) not in sys.path:
            sys.path.append(str(release))
    import autoscript_engine
    return autoscript_engine


def plan_trajectory(start: tuple[int, int], end: tuple[int, int], screen: tuple[int, int],
                    *, steps: int = 30, settings: dict | None = None) -> dict:
    """Preview a path, its cumulative timeFractions and optional predictedMs (zero if unavailable) offline."""
    return native_engine().plan_trajectory(start, end, screen, steps, {} if settings is None else settings)


def read_text(image: bytes | PathLike) -> list[dict]:
    """Run native offline OCR on an encoded image or local image file."""
    return native_engine().ocr_image(image if isinstance(image, bytes) else Path(image).read_bytes())


def ocr(text: str, **options) -> dict:
    return {"type": "ocr", "text": text, **options}


def template(path: PathLike, **options) -> dict:
    return {"type": "template", "template": str(path), **options}


def point(x: int, y: int) -> dict:
    return {"type": "direct", "unit": "px", "x": x, "y": y}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as out:
        try:
            json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
            out.close()
            os.replace(out.name, path)
        finally:
            out.close()
            Path(out.name).unlink(missing_ok=True)


@dataclass
class ReplayResult:
    ok: bool
    error: str
    frames_used: int
    inputs: list[dict]
    detected: list[dict]
    events: list[dict]
    logs: list[str]

    @property
    def steps(self) -> list[str]:
        return [e["step_id"] for e in self.events if e["type"] == "step_started"]


def read_frames(recording: PathLike | list[dict]) -> list[dict]:
    if isinstance(recording, (str, Path)):
        path = Path(recording)
        data = json.loads(path.read_text(encoding="utf-8"))
        frames = data.get("frames") if isinstance(data, dict) else data
        base = path.parent
    else:
        frames = deepcopy(recording)
        base = Path.cwd()
    if not isinstance(frames, list) or not frames:
        raise ValueError("Recording must contain a non-empty frames array")
    for index, frame in enumerate(frames, 1):
        if not isinstance(frame, dict) or not any(k in frame for k in ("image", "ocr", "size")):
            raise ValueError(f"Invalid frame {index}")
        size = frame.get("size", [1280, 720])
        if not isinstance(size, list) or len(size) != 2 or any(type(n) is not int or not 0 < n <= 8192 for n in size):
            raise ValueError(f"Invalid dimensions in frame {index}")
        if "image" in frame:
            frame["image"] = str((base / frame["image"]).resolve())
        if not isinstance(frame.get("ocr", []), list):
            raise ValueError(f"Expected OCR array in frame {index}")
        for word in frame.get("ocr", []):
            bounds = word.get("bounds") if isinstance(word, dict) else None
            if (not isinstance(bounds, list) or len(bounds) != 4 or
                    any(type(v) is not int or not 0 <= v < 2**31 for v in bounds)
                    or not isinstance(word.get("text"), str)):
                raise ValueError(f"Invalid OCR entry in frame {index}")
    return frames


class Recording:
    """Append screenshots to a new, local replay directory, one capture per call."""

    def __init__(self, directory: PathLike):
        self.path = Path(directory) / "recording.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise FileExistsError(self.path)
        self.frames: list[dict] = []

    def add_png(self, png: bytes, *, words: list[dict] | None = None) -> None:
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Expected PNG bytes")
        name = f"{len(self.frames) + 1:05d}.png"
        with (self.path.parent / name).open("xb") as out:
            out.write(png)
        frame = {"image": name}
        if words is not None:
            frame["ocr"] = words
        _save(self.path, {"frames": [*self.frames, frame]})
        self.frames.append(frame)

    def capture(self, config: PathLike, *, words: list[dict] | None = None) -> None:
        engine = native_engine()
        self.add_png(engine.capture_png(str(config)), words=words)


class Workflow:
    """An editable v2 task. Explicit step IDs allow branches and loops."""

    def __init__(self, name: str = "Workflow", *, defaults: dict | None = None):
        self.data = {"schemaVersion": 2, "name": name, "steps": {}}
        if defaults is not None:
            self.data["defaults"] = deepcopy(defaults)
        self.source = Path.cwd() / "workflow.json"
        self._tail: str | None = None

    @classmethod
    def from_dict(cls, data: dict, *, source: PathLike | None = None) -> Workflow:
        workflow = cls()
        if not isinstance(data, dict):
            raise ValueError("Expected a workflow object")
        workflow.data = deepcopy(data)
        if source is not None:
            workflow.source = Path(source).absolute()
        return workflow

    @classmethod
    def load(cls, path: PathLike) -> Workflow:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")), source=path)

    def page(self, name: str, when: Spec) -> Workflow:
        pages = self.data.setdefault("pages", {})
        if not name or name in pages:
            raise ValueError(f"Invalid or duplicate page {name}")
        pages[name] = {"when": deepcopy(when)}
        return self

    def link(self, source: str, destination: str, target: Spec) -> Workflow:
        self.data["pages"][source].setdefault("links", []).append(
            {"to": destination, "target": deepcopy(target)})
        return self

    def step(self, name: str, action: str = "noop", **options) -> Workflow:
        """Add a named graph node without implicitly connecting a branch."""
        if not name or name in self.data["steps"]:
            raise ValueError(f"Invalid or duplicate step {name}")
        self.data.setdefault("entry", name)
        self.data["steps"][name] = {"action": action, **deepcopy(options)}
        self._tail = None
        return self

    def then(self, action: str, *, id: str | None = None, **options) -> Workflow:
        """Append to a linear sequence. Use step() for explicitly connected branches."""
        steps = self.data["steps"]
        name = id or f"step_{len(steps) + 1}"
        previous = self._tail
        if steps and (not previous or "next" in steps[previous]):
            raise ValueError("Use step() after a named graph node or explicit next")
        self.step(name, action, **options)
        if previous:
            steps[previous]["next"] = name
        self._tail = name
        return self

    def goto(self, page: str, *, max_hops: int = 12, **options) -> Workflow:
        return self.then("goto", params={"page": page, "maxHops": max_hops}, **options)

    def click(self, target: Spec, **options) -> Workflow:
        return self.then("click", recognizer=target, **options)

    def wait(self, target: Spec, **options) -> Workflow:
        return self.then("waitFor", recognizer=target, **options)

    def validate(self) -> dict:
        return validate_task_data(self.data, source_name=str(self.source), base_dir=Path.cwd())

    def build(self) -> dict:
        data = merge_project(self.data, self.source)
        result = validate_task_data(data, base_dir=Path.cwd())
        if not result["ok"]:
            raise ValueError("\n".join(result["errors"]))
        return deepcopy(data)

    def save(self, path: PathLike) -> None:
        path = Path(path).absolute()
        self.build()
        data = deepcopy(self.data)
        created_project = None
        try:
            if "project" in data:
                project = self.source.parent / data["project"]
                try:
                    relative = os.path.relpath(project, path.parent)
                except ValueError:
                    # Windows cannot express a relative path across drives or UNC shares.
                    # Keep the project separate and never replace an existing project.
                    snapshot = path.with_suffix(".project.json")
                    contents = project.read_bytes()
                    snapshot.parent.mkdir(parents=True, exist_ok=True)
                    with snapshot.open("xb") as out:
                        created_project = snapshot
                        out.write(contents)
                    relative = snapshot.name
                data["project"] = Path(relative).as_posix()
            _save(path, data)
        except Exception:
            if created_project is not None:
                created_project.unlink(missing_ok=True)
            raise
        self.source, self.data = path, data

    def run(self, config: PathLike, *, entry: str = "", log: Callable[[str], None] | None = None) -> bool:
        """Execute on a real device, using the same per-instance lease as the GUI."""
        engine = native_engine()
        return engine.run_task("", str(config), entry, log, task_data=self.build())

    def replay(self, recording: PathLike | list[dict], *, entry: str = "", timeout_ms: int = 30000) -> ReplayResult:
        engine = native_engine()
        result = engine.replay_task(self.build(), read_frames(recording), entry, timeout_ms)
        return ReplayResult(**result)
