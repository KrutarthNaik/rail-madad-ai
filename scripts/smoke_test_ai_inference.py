"""Smoke-test procedure for Rail Madad AI image, audio, and video inference.

Runs the real ai_pipeline without mocks. Reports honestly whether actual AI
models ran or fell back due to disabled flags, missing packages, or missing
local model weights.
"""
import argparse
from pathlib import Path
import sys
import tempfile
import wave

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.services.ai_pipeline import analyse_evidence, clear_evidence_cache, get_ai_runtime_status


def _build_synthetic_image(target: Path) -> Path:
    img = Image.new("RGB", (640, 200), "white")
    draw = ImageDraw.Draw(img)
    draw.text((24, 70), "NO WATER IN COACH B2 TAP", fill="black")
    img.save(target, format="PNG")
    return target


def _build_synthetic_audio(target: Path) -> Path:
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 16000)
    return target


def _build_synthetic_video(target: Path) -> Path | None:
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    writer = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*"MJPG"), 4.0, (320, 180))
    if not writer.isOpened():
        return None
    try:
        for idx in range(8):
            frame = np.full((180, 320, 3), 240 if idx % 2 == 0 else 40, dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()
    return target


def _run_modality(label: str, path: Path | None, media_type: str) -> dict | None:
    if path is None or not path.is_file():
        print(f"[{label}] SKIPPED (no input file available)")
        return None
    clear_evidence_cache()
    result = analyse_evidence("", [(path, media_type)])
    conf_info = result["confidence_info"]
    print(f"[{label}] input={path.name}")
    print(f"  inference_mode : {conf_info['inference_mode']}")
    print(f"  models_used    : {conf_info['models_used']}")
    print(f"  fallback_used  : {conf_info['fallback_used']}")
    print(f"  category/sev   : {result['category']} / {result['severity']}")
    print(f"  evidence_src   : {result['evidence_sources']}")
    print(f"  statuses       : {result['evidence_statuses']}")
    print(f"  notes          : {result['processing_notes']}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test Rail Madad AI multimodal inference.")
    parser.add_argument("--image", type=Path, default=None, help="Path to a real image attachment")
    parser.add_argument("--audio", type=Path, default=None, help="Path to a real audio attachment")
    parser.add_argument("--video", type=Path, default=None, help="Path to a real video attachment")
    parser.add_argument("--require-real-models", action="store_true", help="Exit non-zero if no real AI model ran")
    args = parser.parse_args()

    settings = get_settings()
    runtime = get_ai_runtime_status()
    print("Configured flags:", {
        "ENABLE_CLIP": settings.enable_clip,
        "CLIP_MODEL_ID": settings.clip_model_id,
        "ENABLE_WHISPER": settings.enable_whisper,
        "WHISPER_MODEL_SIZE": settings.whisper_model_size,
        "ENABLE_OCR": settings.enable_ocr,
        "ENABLE_VIDEO_ANALYSIS": settings.enable_video_analysis,
        "AI_LOCAL_FILES_ONLY": settings.ai_local_files_only,
    })
    print("Runtime availability:", runtime)

    with tempfile.TemporaryDirectory(prefix="rm_smoke_") as tmp:
        tmp_dir = Path(tmp)
        image_path = args.image or _build_synthetic_image(tmp_dir / "synthetic_sign.png")
        audio_path = args.audio or _build_synthetic_audio(tmp_dir / "synthetic_silence.wav")
        video_path = args.video or _build_synthetic_video(tmp_dir / "synthetic_clip.avi")

        results = [
            _run_modality("IMAGE", image_path, "image"),
            _run_modality("AUDIO", audio_path, "audio"),
            _run_modality("VIDEO", video_path, "video"),
        ]

    any_ai = any(r and r["confidence_info"]["inference_mode"] == "ai_assisted" for r in results)
    if args.require_real_models and not any_ai:
        print("FAIL: --require-real-models specified, but all modalities fell back to rules/unavailable.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
