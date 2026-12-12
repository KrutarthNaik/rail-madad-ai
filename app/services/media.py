from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

from PIL import Image, ExifTags, ImageOps

from app.config import get_settings


def _rational_to_float(value):
    try:
        return float(value)
    except Exception:
        try:
            return float(value[0]) / float(value[1])
        except Exception:
            return None


def _gps_to_decimal(values, ref):
    try:
        deg, minute, sec = [_rational_to_float(v) for v in values]
        result = deg + minute / 60 + sec / 3600
        if ref in ("S", "W"):
            result *= -1
        return result
    except Exception:
        return None


def extract_image_metadata(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = {"media_kind": "image"}
    try:
        with Image.open(path) as image:
            data["format"] = image.format
            data["width"] = image.width
            data["height"] = image.height
            exif = image.getexif()
            named = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
            if "DateTimeOriginal" in named:
                data["captured_at"] = str(named["DateTimeOriginal"])
            elif "DateTime" in named:
                data["captured_at"] = str(named["DateTime"])
            gps_raw = exif.get(34853)
            if gps_raw:
                gps = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_raw.items()}
                lat = _gps_to_decimal(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef"))
                lon = _gps_to_decimal(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef"))
                if lat is not None and lon is not None:
                    data["gps"] = {"latitude": lat, "longitude": lon}
    except Exception as exc:
        data["metadata_note"] = f"Could not read image metadata: {type(exc).__name__}"
    return data


@lru_cache(maxsize=2)
def _resolve_tesseract_cmd(configured: str) -> str | None:
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)
    which_path = shutil.which("tesseract")
    if which_path:
        return which_path
    windows_candidates = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
    ]
    for candidate in windows_candidates:
        if str(candidate) and candidate.is_file():
            return str(candidate)
    return None


def extract_ocr_text(path: Path, enabled: bool = True) -> tuple[str, str]:
    if not enabled:
        return "", "disabled"
    try:
        import pytesseract
        tesseract_cmd = _resolve_tesseract_cmd(get_settings().tesseract_cmd)
        if not tesseract_cmd:
            return "", "tesseract_binary_not_found"
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        with Image.open(path) as raw_image:
            prepared = ImageOps.autocontrast(ImageOps.exif_transpose(raw_image).convert("L"))
            text = pytesseract.image_to_string(prepared)
        cleaned = re.sub(r"\s+", " ", text or "").strip()
        if sum(1 for ch in cleaned if ch.isalnum()) < 2:
            return "", "pytesseract_no_text"
        return cleaned, "pytesseract"
    except ImportError:
        return "", "not_installed"
    except Exception as exc:
        return "", f"unavailable:{type(exc).__name__}"


def extract_video_frames(path: Path, enabled: bool = True, max_frames: int = 6) -> tuple[list[Path], dict[str, Any]]:
    info: dict[str, Any] = {"media_kind": "video", "frame_analysis": "not_run"}
    if not enabled:
        info["frame_analysis"] = "disabled"
        return [], info
    cap = None
    frame_dir: Path | None = None
    try:
        import cv2
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            info["frame_analysis"] = "could_not_open"
            return [], info
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        info.update({
            "fps": fps,
            "frame_count": frame_count,
            "duration_seconds": round(frame_count / fps, 2) if fps else None,
        })
        count = min(max(int(max_frames), 1), 12)
        if frame_count > 0:
            sample_count = min(count, frame_count)
            raw_positions = [int((i + 0.5) * frame_count / sample_count) for i in range(sample_count)]
            positions = list(dict.fromkeys(min(max(pos, 0), frame_count - 1) for pos in raw_positions))
        else:
            positions = []
        info["candidate_positions"] = positions

        frame_dir = Path(tempfile.mkdtemp(prefix="rm_frames_"))
        frames: list[Path] = []
        last_thumb = None

        def _maybe_save_frame(frame, idx: int) -> None:
            nonlocal last_thumb
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            thumb = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
            if last_thumb is not None:
                diff = float(cv2.absdiff(thumb, last_thumb).mean())
                if diff < 3.0 and frames:
                    return
            frame_path = frame_dir / f"{path.stem}_frame_{idx}.jpg"
            if cv2.imwrite(str(frame_path), frame):
                frames.append(frame_path)
                last_thumb = thumb

        for idx, pos in enumerate(positions):
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ok, frame = cap.read()
            if ok and frame is not None:
                _maybe_save_frame(frame, idx)

        if not frames:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            for idx in range(count):
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                _maybe_save_frame(frame, idx)

        info["sampled_frames"] = len(frames)
        if not frames:
            shutil.rmtree(frame_dir, ignore_errors=True)
            info["frame_analysis"] = "no_decodable_frames"
            return [], info
        info["frame_analysis"] = "sampled"
        return frames, info
    except ImportError:
        info["frame_analysis"] = "opencv_not_installed"
        return [], info
    except Exception as exc:
        if frame_dir is not None:
            shutil.rmtree(frame_dir, ignore_errors=True)
        info["frame_analysis"] = f"unavailable:{type(exc).__name__}"
        return [], info
    finally:
        if cap is not None:
            cap.release()


def json_metadata(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)
