"""Lightweight upload validation based on file signatures and image decoding."""
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError


ALLOWED_EXTENSIONS = {
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".png": ("image", "image/png"),
    ".webp": ("image", "image/webp"),
    ".mp4": ("video", "video/mp4"),
    ".mov": ("video", "video/quicktime"),
    ".avi": ("video", "video/x-msvideo"),
    ".mkv": ("video", "video/x-matroska"),
    ".mp3": ("audio", "audio/mpeg"),
    ".wav": ("audio", "audio/wav"),
    ".m4a": ("audio", "audio/mp4"),
    ".aac": ("audio", "audio/aac"),
    ".ogg": ("audio", "audio/ogg"),
}

MAX_ATTACHMENTS = 5


def validate_upload(filename: str, content: bytes, max_bytes: int) -> tuple[str, str]:
    """Return (media type, canonical MIME type) or raise a clear client error."""
    ext = Path(filename.replace("\\", "/")).suffix.lower()
    file_info = ALLOWED_EXTENSIONS.get(ext)
    if file_info is None:
        raise HTTPException(400, f"Unsupported attachment type for {Path(filename).name or 'file'}. Choose JPG, PNG, WEBP, MP4, MOV, AVI, MKV, MP3, WAV, M4A, AAC or OGG.")
    if not content:
        raise HTTPException(400, f"{Path(filename).name or 'Attachment'} is empty.")
    if len(content) > max_bytes:
        raise HTTPException(413, f"{Path(filename).name or 'Attachment'} exceeds the {max_bytes // (1024 * 1024)} MB upload limit.")

    media_type, mime_type = file_info
    if media_type == "image":
        expected_format = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[ext]
        try:
            with Image.open(BytesIO(content)) as image:
                if image.format != expected_format:
                    raise ValueError("image format does not match extension")
                image.verify()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            raise HTTPException(400, f"{Path(filename).name or 'Image'} is not a valid {expected_format} image.")
        return file_info

    valid_signature = False
    if ext in {".mp4", ".m4a"}:
        valid_signature = len(content) >= 12 and content[4:8] == b"ftyp"
    elif ext == ".mov":
        valid_signature = len(content) >= 12 and content[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
    elif ext == ".avi":
        valid_signature = len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"AVI "
    elif ext == ".mkv":
        valid_signature = content.startswith(b"\x1a\x45\xdf\xa3")
    elif ext == ".wav":
        valid_signature = len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WAVE"
    elif ext == ".ogg":
        valid_signature = content.startswith(b"OggS")
    elif ext == ".mp3":
        valid_signature = (len(content) >= 10 and content.startswith(b"ID3")) or (len(content) >= 2 and content[0] == 0xFF and content[1] & 0xE0 == 0xE0)
    elif ext == ".aac":
        valid_signature = len(content) >= 2 and content[0] == 0xFF and content[1] & 0xF6 == 0xF0

    if not valid_signature:
        raise HTTPException(400, f"{Path(filename).name or 'Attachment'} content does not match its {ext[1:].upper()} file type.")
    return file_info
