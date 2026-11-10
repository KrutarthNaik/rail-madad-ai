from pathlib import Path
from functools import lru_cache
from typing import Any

from app.config import get_settings
from app.services.audio import transcribe_audio
from app.services.classifier import classify_text
from app.services.media import extract_image_metadata, extract_ocr_text, extract_video_frames

VISION_CANDIDATES = [
    "a dirty train toilet or washroom", "garbage inside a train coach", "a damaged train seat or berth",
    "a broken train door or window", "an electrical fault in a train coach", "a train coach with no water supply",
    "a railway employee behaving rudely", "a security incident inside a train", "a food or catering complaint",
    "a medical emergency inside a train", "a fire or smoke emergency inside a train coach",
    "a passenger who appears injured or unconscious", "a suspicious person or security incident inside a train",
    "a normal train coach with no visible issue",
]


@lru_cache(maxsize=1)
def _get_clip_pipeline():
    settings = get_settings()
    if not settings.enable_clip:
        return None
    try:
        from transformers import pipeline
        # Never try to fetch weights at runtime: offline installations should
        # use a model downloaded/copied onto the machine beforehand.
        return pipeline("zero-shot-image-classification", model=settings.clip_model_id, model_kwargs={"local_files_only": True})
    except Exception:
        return None


def _run_clip(image_path: Path) -> tuple[list[str], float, str]:
    model = _get_clip_pipeline()
    if model is None:
        return [], 0.0, "clip_not_enabled_or_unavailable"
    try:
        predictions = model(str(image_path), candidate_labels=VISION_CANDIDATES)
        top = predictions[:3]
        labels = [item["label"] for item in top]
        score = float(top[0]["score"]) if top else 0.0
        return labels, score, "clip_zero_shot"
    except Exception as exc:
        return [], 0.0, f"clip_error:{type(exc).__name__}"


def analyse_media(path: Path | None, media_type: str, description: str = "") -> dict[str, Any]:
    settings = get_settings()
    transcript, audio_status = "", "not_applicable"
    ocr_text, ocr_status = "", "not_applicable"
    metadata: dict[str, Any] = {}
    vision_labels: list[str] = []
    vision_score = 0.0
    processing_notes: list[str] = []
    frame_paths: list[Path] = []

    if path and media_type == "image":
        metadata = extract_image_metadata(path)
        ocr_text, ocr_status = extract_ocr_text(path, settings.enable_ocr)
        vision_labels, vision_score, vision_status = _run_clip(path)
        processing_notes.extend([f"ocr:{ocr_status}", f"vision:{vision_status}"])
    elif path and media_type == "video":
        frame_paths, metadata = extract_video_frames(path, settings.enable_video_analysis)
        for frame in frame_paths:
            labels, score, status = _run_clip(frame)
            vision_labels.extend(labels[:2])
            vision_score = max(vision_score, score)
        processing_notes.append(f"video:{metadata.get('frame_analysis', 'unknown')}")
        if frame_paths:
            # OCR the first sampled frame when OCR is installed.
            ocr_text, ocr_status = extract_ocr_text(frame_paths[0], settings.enable_ocr)
            processing_notes.append(f"ocr:{ocr_status}")
        if path:
            metadata["filename"] = path.name
    elif path and media_type == "audio":
        transcript, audio_status = transcribe_audio(path, settings.enable_whisper, settings.whisper_model_size)
        metadata = {"media_kind": "audio", "transcription_status": audio_status}
        processing_notes.append(f"audio:{audio_status}")

    combined_text = " ".join(part for part in [description, transcript, ocr_text, " ".join(vision_labels)] if part).strip()
    classification = classify_text(combined_text, vision_labels=vision_labels)
    method_parts = ["keyword_baseline"]
    if vision_labels:
        method_parts.append("clip")
    if transcript:
        method_parts.append("whisper")
    if ocr_text:
        method_parts.append("ocr")

    # If only media is supplied and no enabled model produced evidence, keep uncertainty explicit.
    if path and not combined_text:
        classification.confidence = min(classification.confidence, 0.20)
        classification.summary += " No readable transcript or enabled visual model output was available; please review manually."
    elif vision_labels:
        classification.confidence = round(min(0.97, max(classification.confidence, vision_score)), 2)

    for frame in frame_paths:
        try:
            frame.unlink(missing_ok=True)
        except Exception:
            pass

    return {
        "transcript": transcript,
        "ocr_text": ocr_text,
        "metadata": metadata,
        "vision_labels": vision_labels,
        "vision_score": vision_score,
        "processing_notes": processing_notes,
        "classification": classification,
        "ai_method": "+".join(method_parts),
    }
