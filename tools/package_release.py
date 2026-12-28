"""Build and smoke-test a runtime archive from a fixed public file list."""
import argparse
import hashlib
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
    "docs/WORKFLOW_GUIDE.md", "docs/ARCHITECTURE.md", "docs/RELEASE.md",
    "schemas/config.schema.json", "schemas/task.schema.json",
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
    config = json.loads((destination / "configs/config.json").read_text(encoding="utf-8"))
    if (config["schedule"]["enabled"] is not False or config["taskFile"] != "self_check.json"
            or config.get("device") or config.get("deviceSerial") or config.get("playlist")
            or config.get("controlMode") != "window" or config.get("windowName") != "ASE-SelfCheck-NoTarget"):
        raise ValueError("Unsafe distribution defaults")
    return exe


def smoke_test(directory: Path, exe: str):
    env = os.environ.copy()
    for key in ("ASE_CONFIG_DIR", "DISPLAY", "WAYLAND_DISPLAY", "PYTHONPATH"):
        env.pop(key, None)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for command in (
        [str(directory / exe), "--task", "self_check"],
        [sys.executable, "-c", """
from pathlib import Path
from ui.backend import engine, load_plugins
from ui.main_window import MainWindow
assert engine and hasattr(engine, "step_task")
assert Path(engine.__file__).resolve().parent == Path.cwd()
load_plugins()
assert "jiejieka.collect_cards" in engine.list_actions()
assert engine.run_task("tasks/self_check.json")
engine.shutdown()
"""],
    ):
        subprocess.run(command, cwd=directory, env=env, check=True, timeout=45)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    cmake = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
    version = re.search(r"project\(AutoScriptEngine VERSION ([0-9.]+)", cmake)[1]
    name = f"AutoScriptEngine-{version}-{sysconfig.get_platform()}-cp{sys.version_info.major}{sys.version_info.minor}"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        folder = Path(tmp)
        exe = stage(folder / name, args.build.resolve())
        fmt = "zip" if platform.system() == "Windows" else "gztar"
        archive = Path(shutil.make_archive(str(folder / name), fmt, root_dir=folder, base_dir=name))
        extracted = folder / "verify"
        shutil.unpack_archive(archive, extracted)
        smoke_test(extracted / name, exe)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        checksum = folder / (archive.name + ".sha256")
        checksum.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
        archive.replace(output / archive.name)
        checksum.replace(output / checksum.name)
        print(output / archive.name, digest)


if __name__ == "__main__":
    main()
