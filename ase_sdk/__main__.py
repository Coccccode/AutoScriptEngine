"""Offline CLI. Never dispatch to a physical device."""
import argparse
from dataclasses import asdict
import json
import sys

from . import Workflow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow")
    parser.add_argument("recording")
    parser.add_argument("--entry", default="")
    parser.add_argument("--timeout-ms", type=int, default=30000)
    args = parser.parse_args()
    try:
        result = Workflow.load(args.workflow).replay(
            args.recording, entry=args.entry, timeout_ms=args.timeout_ms)
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
