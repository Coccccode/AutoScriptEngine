#!/usr/bin/env python3
"""Cross-platform (Ubuntu + Windows) RapidOCR TCP server compatible with PaddleOCR-json protocol.

Speaks the exact newline-delimited JSON TCP protocol expected by ase::PaddleOcrClient:
  Request:  {"image_base64": "<base64-encoded PNG/JPG>"}  or  {"image_path": "/path/to/img.png"}
  Response: {"code": 100, "data": [{"text": "...", "score": 0.98, "box": [[x1,y1],[x2,y1],[x2,y2],[x1,y2]]}]}
"""

from __future__ import annotations

import argparse
import base64
import json
import signal
import socketserver
import sys
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError as exc:
    sys.stderr.write(
        "缺少 rapidocr-onnxruntime，请执行:\n"
        "  python3 -m pip install rapidocr-onnxruntime\n"
    )
    raise SystemExit(1) from exc


_OCR_ENGINE: RapidOCR | None = None
_OCR_LOCK = threading.Lock()


def _get_engine() -> RapidOCR:
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _decode_request_image(req: dict[str, Any]) -> np.ndarray | None:
    b64 = req.get("image_base64")
    if isinstance(b64, str) and b64:
        raw = base64.b64decode(b64)
        arr = np.frombuffer(raw, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)

    img_path = req.get("image_path")
    if isinstance(img_path, str) and img_path and Path(img_path).exists():
        return cv2.imread(img_path, cv2.IMREAD_COLOR)

    return None


def _run_ocr(image: np.ndarray) -> dict[str, Any]:
    with _OCR_LOCK:
        engine = _get_engine()
        result, _elapse = engine(image)

    if not result:
        return {"code": 101, "data": []}

    items: list[dict[str, Any]] = []
    for entry in result:
        if not entry or len(entry) < 3:
            continue
        box_pts, text, score = entry[0], entry[1], entry[2]
        box = [[int(round(pt[0])), int(round(pt[1]))] for pt in box_pts]
        items.append(
            {
                "text": str(text),
                "score": float(score),
                "box": box,
            }
        )

    return {"code": 100 if items else 101, "data": items}


class OcrTcpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        try:
            raw_line = self.rfile.readline(32 * 1024 * 1024)
            if not raw_line or not raw_line.strip():
                # Readiness probe connection (connect + immediate close)
                return

            req = json.loads(raw_line.decode("utf-8", errors="replace"))
            if not isinstance(req, dict):
                resp = {"code": 400, "data": []}
            else:
                img = _decode_request_image(req)
                if img is None or img.size == 0:
                    resp = {"code": 400, "data": []}
                else:
                    resp = _run_ocr(img)

            payload = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
            self.wfile.write(payload)
            self.wfile.flush()
        except Exception as exc:
            try:
                err_payload = (json.dumps({"code": 500, "data": [], "error": str(exc)}) + "\n").encode("utf-8")
                self.wfile.write(err_payload)
                self.wfile.flush()
            except Exception:
                pass


class ReusableTcpServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    parser = argparse.ArgumentParser(description="AutoScriptEngine RapidOCR TCP Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8888)
    args = parser.parse_args()

    # Pre-warm models before binding port so readiness checks succeed immediately once listening
    _get_engine()

    server = ReusableTcpServer((args.host, args.port), OcrTcpHandler)

    def _shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    sys.stdout.write(f"[ocr_server] RapidOCR listening on {args.host}:{args.port}\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
