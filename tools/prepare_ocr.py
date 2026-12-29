"""Extract only the pinned native CPU runtime, notices and PP-OCRv4 model files."""
import argparse
import hashlib
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = "1.23.2"
MODELS = "1.4.4"
MODEL_HASH = "971d7d5f223a7a808662229df1ef69893809d8457d834e6373d3854bc1782cbf"
TARGETS = {
    "Linux": ("manylinux_2_27_x86_64", "da44b99206e77734c5819aa2142c69e64f3b46edc3bd314f6a45a932defc0b3e",
              ["libonnxruntime.so.1.23.2", "libonnxruntime_providers_shared.so"]),
    "Windows": ("win_amd64", "902c756d8b633ce0dedd889b7c08459433fbcf35e9c38d1c03ddc020f0648c6e",
                ["onnxruntime.dll", "onnxruntime_providers_shared.dll"]),
}
MODEL_FILES = ["ch_PP-OCRv4_det_infer.onnx", "ch_PP-OCRv4_rec_infer.onnx"]


def extract(wheels, dest, system):
    target, digest, libraries = TARGETS[system]
    dest.mkdir(parents=True, exist_ok=True)
    for pattern, expected, files in [
        (f"onnxruntime-{RUNTIME}-cp311-cp311-{target}*.whl", digest,
         ["onnxruntime/LICENSE", "onnxruntime/ThirdPartyNotices.txt",
          *("onnxruntime/capi/" + name for name in libraries)]),
        (f"rapidocr_onnxruntime-{MODELS}-*.whl", MODEL_HASH,
         ["rapidocr_onnxruntime/models/" + name for name in MODEL_FILES]),
    ]:
        wheel = next(wheels.glob(pattern), None)
        if not wheel or hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Missing or unexpected OCR wheel: {pattern}")
        with ZipFile(wheel) as archive:
            for name in files:
                output = dest / Path(name).name
                data = archive.read(name)
                if not output.exists() or output.read_bytes() != data:
                    with tempfile.NamedTemporaryFile(dir=dest, delete=False) as temp:
                        temp.write(data)
                    Path(temp.name).replace(output)
                if system == "Linux":
                    output.chmod(0o644)
    (dest / "Apache-2.0").write_bytes((ROOT / "licenses/Apache-2.0").read_bytes())
    (dest / "MODELS.txt").write_text(
        f"PP-OCRv4 detection and recognition models from rapidocr-onnxruntime {MODELS} (Apache-2.0).\n"
        "https://github.com/RapidAI/RapidOCR\nhttps://github.com/PaddlePaddle/PaddleOCR\n"
        f"ONNX Runtime CPU {RUNTIME} (MIT). See LICENSE and ThirdPartyNotices.txt.\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path)
    args = parser.parse_args()
    system = platform.system()
    if system not in TARGETS or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("Native OCR package targets Windows and Linux x86-64")
    with tempfile.TemporaryDirectory() as tmp:
        wheels = args.wheel_dir or Path(tmp)
        if not args.wheel_dir:
            subprocess.run([sys.executable, "-m", "pip", "download", "--dest", tmp, "--only-binary=:all:",
                            "--platform", TARGETS[system][0], "--python-version", "311", "--no-deps",
                            f"onnxruntime=={RUNTIME}", f"rapidocr-onnxruntime=={MODELS}"], check=True)
        extract(wheels, ROOT / "vendor/ocr", system)
    print("Native OCR runtime and models ready in vendor/ocr")


if __name__ == "__main__":
    main()
