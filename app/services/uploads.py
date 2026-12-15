"""Lightweight upload validation, storage resolution, and media range helpers."""
from io import BytesIO
import logging
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError

_upload_logger = logging.getLogger("rail_madad.uploads")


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

IMAGE_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
MAX_ATTACHMENTS = 5


def _has_valid_media_signature(ext: str, header: bytes) -> bool:
    if ext in {".mp4", ".m4a"}:
        return len(header) >= 12 and header[4:8] == b"ftyp"
    if ext == ".mov":
        return len(header) >= 12 and header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
    if ext == ".avi":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI "
    if ext == ".mkv":
        return header.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".wav":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if ext == ".ogg":
        return header.startswith(b"OggS")
    if ext == ".mp3":
        return (len(header) >= 10 and header.startswith(b"ID3")) or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0)
    if ext == ".aac":
        return len(header) >= 2 and header[0] == 0xFF and header[1] & 0xF6 == 0xF0
    return False


def _verify_image_source(source: Path | BytesIO, ext: str) -> None:
    expected_format = IMAGE_FORMATS[ext]
    with Image.open(source) as image:
        if image.format != expected_format:
            raise ValueError("image format does not match extension")
        image.verify()


def canonical_media_info(filename: str) -> tuple[str, str, str]:
    """Return (extension, media_type, canonical MIME type) for an allowed attachment."""
    ext = Path((filename or "").replace("\\", "/")).suffix.lower()
    file_info = ALLOWED_EXTENSIONS.get(ext)
    if file_info is None:
        raise HTTPException(422, "Attachment file type is unsupported or invalid.")
    return ext, file_info[0], file_info[1]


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

    media_type, _mime_type = file_info
    if media_type == "image":
        try:
            _verify_image_source(BytesIO(content), ext)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            expected_format = IMAGE_FORMATS[ext]
            raise HTTPException(400, f"{Path(filename).name or 'Image'} is not a valid {expected_format} image.")
        return file_info

    if not _has_valid_media_signature(ext, content[:16]):
        raise HTTPException(400, f"{Path(filename).name or 'Attachment'} content does not match its {ext[1:].upper()} file type.")
    return file_info


def validate_stored_bytes(filename: str, content: bytes) -> tuple[str, str]:
    """Verify retrieved cloud attachment bytes before serving."""
    ext, media_type, content_type = canonical_media_info(filename)
    if not content:
        raise HTTPException(422, "Attachment file is corrupted or unreadable.")
    if media_type == "image":
        try:
            _verify_image_source(BytesIO(content), ext)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, "Attachment file is corrupted or unreadable.") from exc
        return media_type, content_type
    if not _has_valid_media_signature(ext, content[:16]):
        raise HTTPException(422, "Attachment file is corrupted or unreadable.")
    return media_type, content_type


def validate_stored_local_file(filename: str, path: Path) -> tuple[str, str, int]:
    """Verify local attachment file exists, is non-empty, and matches its declared media type."""
    if not path.is_file():
        raise HTTPException(404, "Attachment file is unavailable or missing.")
    ext, media_type, content_type = canonical_media_info(filename)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise HTTPException(404, "Attachment file is unavailable or missing.") from exc
    if size <= 0:
        raise HTTPException(422, "Attachment file is corrupted or unreadable.")
    if media_type == "image":
        try:
            _verify_image_source(path, ext)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, "Attachment file is corrupted or unreadable.") from exc
        return media_type, content_type, size
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError as exc:
        raise HTTPException(422, "Attachment file is corrupted or unreadable.") from exc
    if not _has_valid_media_signature(ext, header):
        raise HTTPException(422, "Attachment file is corrupted or unreadable.")
    return media_type, content_type, size


def resolve_local_attachment_path(storage_path: str, upload_dir: Path) -> Path:
    """Resolve a stored local attachment path strictly inside upload_dir without following symlinks."""
    if not storage_path or "\x00" in storage_path:
        raise HTTPException(404, "Attachment file is unavailable or missing.")
    root = upload_dir.resolve()
    normalized = storage_path.replace("\\", "/")
    raw = Path(storage_path)
    if raw.is_symlink():
        raise HTTPException(403, "Invalid attachment storage path.")
    candidate = raw.resolve() if raw.is_absolute() else (root / normalized).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(403, "Invalid attachment storage path.") from exc
    if candidate == root or candidate.is_symlink():
        raise HTTPException(403, "Invalid attachment storage path.")
    return candidate


def validate_blob_pathname(storage_path: str, complaint_id: str) -> str:
    """Validate private Vercel Blob pathname against expected complaint prefix and traversal."""
    if not storage_path.startswith("vercel-blob:"):
        raise HTTPException(403, "Invalid attachment storage path.")
    pathname = storage_path.removeprefix("vercel-blob:")
    if not pathname or "\x00" in pathname or "\\" in pathname or pathname.startswith("/"):
        raise HTTPException(403, "Invalid attachment storage path.")
    parts = pathname.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise HTTPException(403, "Invalid attachment storage path.")
    if not pathname.startswith(f"complaints/{complaint_id}/"):
        raise HTTPException(403, "Invalid attachment storage path.")
    return pathname


async def fetch_private_blob(pathname: str, blob_store_id: str, *, blob_token: str = "") -> bytes:
    """Retrieve attachment bytes from configured private Vercel Blob storage."""
    if not (blob_store_id or blob_token):
        raise HTTPException(503, "Private cloud storage is not configured for this deployment.")
    try:
        from vercel import blob
    except ImportError as exc:
        raise HTTPException(503, "Private cloud storage SDK is unavailable.") from exc
    try:
        result = await blob.get_blob(pathname, access="private")
    except Exception as exc:
        if type(exc).__name__ == "BlobNotFoundError" or getattr(exc, "status_code", None) == 404:
            raise HTTPException(404, "Attachment file is unavailable or missing.") from exc
        raise HTTPException(502, "Private cloud attachment could not be retrieved.") from exc
    if result is None or getattr(result, "body", None) is None:
        raise HTTPException(404, "Attachment file is unavailable or missing.")
    return bytes(result.body)


async def cleanup_private_blobs(storage_paths: list[str]) -> None:
    """Best-effort deletion of orphaned Vercel Blob objects after failed uploads or DB errors."""
    targets = [p.removeprefix("vercel-blob:") for p in storage_paths if p and p.startswith("vercel-blob:")]
    if not targets:
        return
    try:
        from vercel import blob
    except ImportError:
        return
    delete_fn = getattr(blob, "delete_blob", None)
    if delete_fn is None:
        return
    for pathname in targets:
        try:
            await delete_fn(pathname)
        except Exception as exc:
            _upload_logger.warning("Orphaned Blob cleanup failed: %s", exc.__class__.__name__)


def parse_range_header(range_header: str | None, total_size: int) -> tuple[int, int] | None:
    """Parse an HTTP Range header (single byte range) or raise 416 if unsatisfiable."""
    if not range_header:
        return None
    cleaned = range_header.strip()
    if not cleaned.lower().startswith("bytes="):
        return None
    if total_size <= 0:
        raise HTTPException(416, "Requested media range is not satisfiable.", headers={"Content-Range": f"bytes */{total_size}"})
    spec = cleaned[6:].strip()
    if not spec or "," in spec or "-" not in spec:
        raise HTTPException(416, "Requested media range is not satisfiable.", headers={"Content-Range": f"bytes */{total_size}"})
    start_str, end_str = spec.split("-", 1)
    start_str = start_str.strip()
    end_str = end_str.strip()
    try:
        if not start_str and end_str:
            suffix = int(end_str)
            if suffix <= 0:
                raise ValueError("invalid suffix")
            start = max(0, total_size - suffix)
            end = total_size - 1
        elif start_str and not end_str:
            start = int(start_str)
            if start < 0 or start >= total_size:
                raise ValueError("start out of range")
            end = total_size - 1
        elif start_str and end_str:
            start = int(start_str)
            end = int(end_str)
            if start < 0 or end < start or start >= total_size:
                raise ValueError("range out of bounds")
            end = min(end, total_size - 1)
        else:
            raise ValueError("empty range")
    except ValueError as exc:
        raise HTTPException(416, "Requested media range is not satisfiable.", headers={"Content-Range": f"bytes */{total_size}"}) from exc
    return start, end


def build_content_disposition(filename: str, download: bool) -> str:
    """Build an injection-safe Content-Disposition header with RFC 5987 UTF-8 filename."""
    base = Path((filename or "").replace("\\", "/")).name or "attachment"
    clean = "".join(ch for ch in base if ord(ch) >= 32 and ord(ch) != 127).strip() or "attachment"
    ascii_fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\", ";"} else "_" for ch in clean)
    disposition = "attachment" if download else "inline"
    return f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(clean)}'


def iter_file_range(path: Path, start: int, length: int, chunk_size: int = 65536) -> Iterator[bytes]:
    """Stream a byte range from a local file without loading it fully into memory."""
    with path.open("rb") as handle:
        handle.seek(start)
        remaining = length
        while remaining > 0:
            chunk = handle.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
