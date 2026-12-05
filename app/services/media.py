from datetime import datetime
from pathlib import Path
from typing import Any
import json

from PIL import Image, ExifTags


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


def extract_ocr_text(path: Path, enabled: bool = True) -> tuple[str, str]:
    if not enabled:
        return "", "disabled"
    try:
        import pytesseract
        with Image.open(path) as image:
            text = pytesseract.image_to_string(image)
        return text.strip(), "pytesseract"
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
    try:
        import cv2
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            info["frame_analysis"] = "could_not_open"
            return [], info
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        info.update({"fps": fps, "frame_count": frame_count,
                     "duration_seconds": round(frame_count / fps, 2) if fps else None})
        max_frames = min(max(int(max_frames), 1), 12)
        count = min(max_frames, frame_count) if frame_count else max_frames
        frames: list[Path] = []
        # Sample evenly through the clip rather than decoding every frame.
        positions = [int(i * max(frame_count - 1, 0) / max(count - 1, 1)) for i in range(count)] if frame_count else []
        for idx, pos in enumerate(positions):
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ok, frame = cap.read()
            if not ok:
                continue
            frame_path = path.parent / f"{path.stem}_frame_{idx}.jpg"
            if cv2.imwrite(str(frame_path), frame):
                frames.append(frame_path)
        if not frame_count:
            for idx in range(count):
                ok, frame = cap.read()
                if not ok:
                    break
                frame_path = path.parent / f"{path.stem}_frame_{idx}.jpg"
                if cv2.imwrite(str(frame_path), frame):
                    frames.append(frame_path)
        info["sampled_frames"] = len(frames)
        info["frame_analysis"] = "sampled"
        return frames, info
    except ImportError:
        info["frame_analysis"] = "opencv_not_installed"
        return [], info
    except Exception as exc:
        info["frame_analysis"] = f"unavailable:{type(exc).__name__}"
        return [], info
    finally:
        if cap is not None:
            cap.release()


def json_metadata(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)
