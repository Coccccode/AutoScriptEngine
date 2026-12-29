import os
from pathlib import Path
import sys


def main() -> None:
    if getattr(sys, "frozen", False):
        # Desktop shortcuts can start the executable in an unrelated directory.
        os.chdir(Path(sys.executable).resolve().parent)
        for stream in ("stdout", "stderr"):
            if getattr(sys, stream) is None:
                setattr(sys, stream, open(os.devnull, "w", encoding="utf-8"))
    try:
        from ui.main_window import main as run_qt
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            sys.stderr.write(
                "缺少 PySide6，请先安装依赖:\n"
                "  python3 -m pip install -r requirements.txt\n"
            )
            raise SystemExit(1) from exc
        raise
    if sys.argv[1:] == ["--self-check"]:
        from PySide6.QtWidgets import QApplication
        from ui.backend import engine, load_plugins, validate_task, TASKS_DIR
        from ui.workflow_editor import WorkflowEditorDialog

        app = QApplication(sys.argv)
        task = TASKS_DIR / "self_check.json"
        if engine is None or "jiejieka" not in load_plugins() or not validate_task(task)[0]:
            raise SystemExit(1)
        if getattr(sys, "frozen", False):
            for mode in ("onnx", "mousecrack"):
                if engine.preview_humanization({"trajectory": mode})["trajectory"] != mode:
                    raise SystemExit(f"Built-in trajectory model unavailable ({mode})")
            from ase_sdk import Workflow
            demo = TASKS_DIR.parent / "examples" / "shop"
            if not Workflow.load(demo / "read_text.json").replay(demo / "ocr_frames.json").ok:
                raise SystemExit(1)
        editor = WorkflowEditorDialog(task)
        editor.show()
        app.processEvents()
        editor.close()
        engine.shutdown()
        return
    run_qt()


if __name__ == "__main__":
    main()
