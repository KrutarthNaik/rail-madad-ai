from functools import lru_cache
from pathlib import Path

from app.config import get_settings

_SILENCE_HALLUCINATIONS = {
    "thank you",
    "thank you.",
    "thanks for watching",
    "thanks for watching.",
    "you",
    "bye",
    "bye.",
}


@lru_cache(maxsize=2)
def _get_whisper_model(model_size: str, local_files_only: bool = True):
    from faster_whisper import WhisperModel
    # Model files must already be available locally when local_files_only=True.
    return WhisperModel(model_size, device="cpu", compute_type="int8", local_files_only=local_files_only)


def _collect_segments(segments) -> tuple[str, float]:
    kept: list[str] = []
    probs: list[float] = []
    for segment in segments:
        text = (getattr(segment, "text", "") or "").strip()
        if not text:
            continue
        no_speech_prob = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
        if no_speech_prob > 0.85:
            continue
        kept.append(text)
        probs.append(no_speech_prob)
    transcript = " ".join(kept).strip()
    avg_no_speech = sum(probs) / len(probs) if probs else 0.0
    if transcript.lower() in _SILENCE_HALLUCINATIONS and avg_no_speech > 0.6:
        return "", avg_no_speech
    return transcript, avg_no_speech


def transcribe_audio(
    path: Path,
    enabled: bool = False,
    model_size: str = "base",
    local_files_only: bool | None = None,
) -> tuple[str, str]:
    """Transcribe speech using optional faster-whisper; returns (transcript, status)."""
    if not enabled:
        return "", "disabled"
    if not path.is_file() or path.stat().st_size <= 0:
        return "", "empty_or_missing_audio"
    local_only = get_settings().ai_local_files_only if local_files_only is None else local_files_only
    try:
        model = _get_whisper_model(model_size, local_only)
        segments, info = model.transcribe(str(path), task="translate", vad_filter=True)
        transcript, _ = _collect_segments(segments)
        if not transcript:
            # Retry without VAD for short clips where Silero VAD can trim brief speech.
            segments, info = model.transcribe(str(path), task="translate", vad_filter=False)
            transcript, _ = _collect_segments(segments)
        language = getattr(info, "language", None)
        if not transcript:
            return "", f"faster_whisper_no_speech:{language or 'unknown'}"
        return transcript, f"faster-whisper-to-English:{language or 'detected'}"
    except ImportError:
        return "", "faster_whisper_not_installed"
    except Exception as exc:
        return "", f"unavailable:{type(exc).__name__}"
