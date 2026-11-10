from pathlib import Path


def transcribe_audio(path: Path, enabled: bool = False, model_size: str = "small") -> tuple[str, str]:
    """Transcribe speech using optional faster-whisper; returns (transcript, status)."""
    if not enabled:
        return "", "disabled"
    try:
        from faster_whisper import WhisperModel
        # Model files must be present in the local faster-whisper cache.
        model = WhisperModel(model_size, device="cpu", compute_type="int8", local_files_only=True)
        segments, info = model.transcribe(str(path), task="translate", vad_filter=True)
        transcript = " ".join(segment.text.strip() for segment in segments).strip()
        language = getattr(info, "language", None)
        return transcript, f"faster-whisper-to-English:{language or 'detected'}"
    except ImportError:
        return "", "faster_whisper_not_installed"
    except Exception as exc:
        return "", f"unavailable:{type(exc).__name__}"
