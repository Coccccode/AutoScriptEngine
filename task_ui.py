import sys


def main() -> None:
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
    run_qt()


if __name__ == "__main__":
    main()
