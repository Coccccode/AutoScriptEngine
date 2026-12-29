"""Build and smoke-test a runtime archive from a fixed public file list."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_FILES = (
    "LICENSE.txt", "README.md", "requirements.txt", "task_ui.py",
    "docs/WORKFLOW_GUIDE.md", "docs/ARCHITECTURE.md", "docs/RELEASE.md", "docs/RELEASE_NOTES.md",
    "schemas/config.schema.json", "schemas/task.schema.json", "schemas/project.schema.json",
    "examples/shop/enter.png", "examples/shop/read_text.json", "examples/shop/ocr_frames.json",
    "examples/shop/recording.json", "examples/shop/recover.json", "examples/shop/recovery_frames.json",
    "ase_sdk/__init__.py", "ase_sdk/__main__.py", "docs/SDK_REPLAY.md",
    "third_party/cursor/model.onnx", "third_party/cursor/LICENSE", "third_party/cursor/README.md",
    "third_party/cursor/mousecrack/step.onnx", "third_party/cursor/mousecrack/LICENSE",
    "third_party/cursor/mousecrack/README.md",
    "ui/humanization.py", "ui/page_editor.py", "ui/replay.py",
    "examples/shop/project.json", "examples/shop/tasks/inspect.json", "docs/NAVIGATION.md",
    "tasks/self_check.json", "tasks/start.json", "tasks/JieJieKa.json",
    "tools/validate_tasks.py", "tools/ocr_server.py",
    "plugins/__init__.py", "plugins/jiejieka/__init__.py", "plugins/jiejieka/plugin.py",
    "ui/__init__.py", "ui/backend.py", "ui/dialogs.py", "ui/instance_state.py",
    "ui/main_window.py", "ui/preview_canvas.py", "ui/scheduler.py",
    "ui/theme.py", "ui/workflow_editor.py",
)


def stage(destination: Path, build: Path):
    exe = "ase_cli.exe" if os.name == "nt" else "ase_cli"
    extension = "autoscript_engine" + sysconfig.get_config_var("EXT_SUFFIX")
    files = {name: ROOT / name for name in RUNTIME_FILES}
    if __package__:
        from .prepare_ocr import MODEL_FILES, TARGETS
    else:
        from prepare_ocr import MODEL_FILES, TARGETS
    assets = [*MODEL_FILES, *TARGETS[platform.system()][2], "LICENSE", "ThirdPartyNotices.txt", "MODELS.txt", "Apache-2.0"]
    for asset in assets:
        name = "vendor/ocr/" + asset
        files[name] = ROOT / name
    files["configs/config.json"] = ROOT / "configs/config.example.json"
    for output, parent in ((exe, build), (extension, ROOT)):
        source = parent / "Release" / output if os.name == "nt" else parent / output
        files[output] = source if source.is_file() else parent / output
    for name, source in files.items():
        if source.is_symlink() or not source.is_file():
            raise FileNotFoundError(f"Missing or linked release input: {source}")
        target = destination / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(source, target)
        if os.name == "posix" and name.startswith("vendor/ocr/"):
            target.chmod(0o644)
    cursor_digest = hashlib.sha256((destination / "third_party/cursor/model.onnx").read_bytes()).hexdigest()
    if cursor_digest != "72a01a9d72aef7ac202d5317bef5f45188332684200ff3af8e7ee5bd1e6ede1e":
        raise ValueError("Unexpected cursor trajectory weights")
    step = destination / "third_party/cursor/mousecrack/step.onnx"
    if hashlib.sha256(step.read_bytes()).hexdigest() != "8765ccb817babd8abeaea809632f42a49a5a948ada7ecb04568df3004ed48e32":
        raise ValueError("Unexpected Mousecrack Standard weights")
    config = json.loads((destination / "configs/config.json").read_text(encoding="utf-8"))
    if (config["schedule"]["enabled"] is not False or config["taskFile"] != "self_check.json"
            or config.get("device") or config.get("deviceSerial") or config.get("playlist")
            or config.get("controlMode") != "window" or config.get("windowName") != "ASE-SelfCheck-NoTarget"):
        raise ValueError("Unsafe distribution defaults")
    return exe


def bundle_desktop(destination: Path, work: Path):
    # Keep the C++ extension next to the launcher, so the CLI and Python API
    # share the same OpenCV installation and the same runtime files.
    if os.name == "nt":
        dll_dir = Path(os.environ["OPENCV_BIN_DIR"])
        dlls = [p for p in dll_dir.glob("opencv_world*.dll") if not p.stem.endswith("d")]
        if len(dlls) != 1:
            raise ValueError("Expected one release opencv_world DLL")
        shutil.copy2(dlls[0], destination)
        for filename in ("LICENSE", "LICENSE.txt"):
            license_file = dll_dir.parents[3] / filename
            if license_file.is_file():
                shutil.copy2(license_file, destination / "OpenCV-LICENSE.txt")
                break
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
        "--windowed", "--noupx", "--name", "AutoScriptEngine",
        "--distpath", str(work / "app"), "--workpath", str(work / "build"),
        "--specpath", str(work), "--exclude-module", "autoscript_engine",
        "--exclude-module", "tools.ocr_server", "--hidden-import", "tools.validate_tasks",
        "--copy-metadata", "PySide6_Essentials", "--copy-metadata", "shiboken6",
        str(destination / "task_ui.py"),
    ], cwd=destination, check=True)
    shutil.copytree(work / "app" / "AutoScriptEngine", destination, dirs_exist_ok=True)
    licenses = destination / "licenses"
    licenses.mkdir()
    for name in ("GPL-3", "LGPL-3"):
        shutil.copy2(ROOT / "licenses" / name, licenses)
    for parent in (Path(sys.base_prefix), Path(os.__file__).parent):
        python_license = parent / "LICENSE.txt"
        if python_license.is_file():
            shutil.copy2(python_license, licenses / "Python.txt")
            break
    qt_version = importlib.metadata.version("PySide6_Essentials")
    (licenses / "README.txt").write_text(
        f"Qt for Python (PySide6, Shiboken6) and Qt {qt_version}, The Qt Company Ltd. "
        "and contributors. Distributed as unmodified shared libraries under LGPL v3.\n"
        "Sources: https://download.qt.io/archive/qt/ and https://download.qt.io/official_releases/QtForPython/\n"
        "The libraries in _internal can be replaced with ABI-compatible builds.\n"
        "Python: https://www.python.org/downloads/\n"
        "OpenCV: https://opencv.org/releases/\n", encoding="utf-8")
    return "AutoScriptEngine.exe" if os.name == "nt" else "AutoScriptEngine"


def smoke_test(directory: Path, exe: str, desktop: str | None):
    env = os.environ.copy()
    for key in ("ASE_CONFIG_DIR", "DISPLAY", "WAYLAND_DISPLAY", "PYTHONPATH"):
        env.pop(key, None)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if desktop:
        env.pop("OPENCV_BIN_DIR", None)
        env.pop("ASE_DLL_DIRS", None)
        subprocess.run([str(directory / desktop), "--self-check"], cwd=directory.parent,
                       env=env, check=True, timeout=90)
    for command in (
        [str(directory / exe), "--ocr-check"],
        [str(directory / exe), "--trajectory-check"],
        [str(directory / exe), "--task", "self_check"],
        [sys.executable, "-c", """
from pathlib import Path
from ui.backend import engine, load_plugins
from ui.main_window import MainWindow
assert engine and hasattr(engine, "step_task")
assert Path(engine.__file__).resolve().parent == Path.cwd()
load_plugins()
assert "jiejieka.collect_cards" in engine.list_actions()
assert engine.native_ocr_available()
preview = engine.preview_humanization({})
assert len(preview["clicks"]) == 64 and preview["trajectory"] == "onnx"
mdn = engine.preview_humanization({"trajectory": "mousecrack"})
assert mdn["trajectory"] == "mousecrack" and mdn["predictedMs"] > 0
assert len(mdn["timeFractions"]) == len(mdn["path"]) == 31
assert "goto" in engine.list_actions()
from ase_sdk import Workflow
from ui.page_editor import PageEditor
from ui.replay import ReplayDialog
assert Workflow.load("examples/shop/tasks/inspect.json").replay("examples/shop/recording.json").ok
assert Workflow.load("examples/shop/read_text.json").replay("examples/shop/ocr_frames.json").ok
assert Workflow.load("examples/shop/recover.json").replay("examples/shop/recovery_frames.json").ok
from tools.validate_tasks import validate_task_file
assert validate_task_file("examples/shop/tasks/inspect.json")["ok"]
assert engine.run_task("tasks/self_check.json")
engine.shutdown()
"""],
    ):
        subprocess.run(command, cwd=directory, env=env, check=True, timeout=45)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--desktop", action="store_true", help="Include a native GUI launcher, Python and Qt")
    args = parser.parse_args()
    cmake = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
    version = re.search(r"project\(AutoScriptEngine VERSION ([0-9.]+)", cmake)[1]
    name = f"AutoScriptEngine-{version}-{sysconfig.get_platform()}-cp{sys.version_info.major}{sys.version_info.minor}"
    if args.desktop:
        name = f"AutoScriptEngine-{version}-{sysconfig.get_platform()}-desktop"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        folder = Path(tmp)
        exe = stage(folder / name, args.build.resolve())
        desktop = bundle_desktop(folder / name, folder) if args.desktop else None
        fmt = "zip" if platform.system() == "Windows" else "gztar"
        archive = Path(shutil.make_archive(str(folder / name), fmt, root_dir=folder, base_dir=name))
        extracted = folder / "verify"
        shutil.unpack_archive(archive, extracted)
        smoke_test(extracted / name, exe, desktop)
        sha = hashlib.sha256()
        with archive.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(chunk)
        digest = sha.hexdigest()
        checksum = folder / (archive.name + ".sha256")
        checksum.write_bytes(f"{digest}  {archive.name}\n".encode("ascii"))
        archive.replace(output / archive.name)
        checksum.replace(output / checksum.name)
        print(output / archive.name, digest)


if __name__ == "__main__":
    main()
