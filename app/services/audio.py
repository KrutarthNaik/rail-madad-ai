from pathlib import Path
from functools import lru_cache


@lru_cache(maxsize=2)
def _get_whisper_model(model_size: str):
    from faster_whisper import WhisperModel
    # Model files must already be available locally; never download during a request.
    return WhisperModel(model_size, device="cpu", compute_type="int8", local_files_only=True)


def transcribe_audio(path: Path, enabled: bool = False, model_size: str = "small") -> tuple[str, str]:
    """Transcribe speech using optional faster-whisper; returns (transcript, status)."""
    if not enabled:
        return "", "disabled"
    try:
        model = _get_whisper_model(model_size)
        segments, info = model.transcribe(str(path), task="translate", vad_filter=True)
        transcript = " ".join(segment.text.strip() for segment in segments).strip()
        language = getattr(info, "language", None)
        return transcript, f"faster-whisper-to-English:{language or 'detected'}"
    except ImportError:
        return "", "faster_whisper_not_installed"
    except Exception as exc:
        return "", f"unavailable:{type(exc).__name__}"
