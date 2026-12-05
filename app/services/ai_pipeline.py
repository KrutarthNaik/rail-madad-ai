"""Lazy, offline-first evidence extraction and rule-based complaint prediction."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from app.config import get_settings
from app.services.audio import transcribe_audio
from app.services.classifier import Classification, classify_text
from app.services.media import extract_image_metadata, extract_ocr_text, extract_video_frames

VISION_CANDIDATES = [
    "a dirty train toilet or washroom", "garbage inside a train coach", "a damaged train seat or berth",
    "a broken train door or window", "an electrical fault in a train coach", "a train coach with no water supply",
    "a railway employee behaving rudely", "a security incident inside a train", "a food or catering complaint",
    "a medical emergency inside a train", "a fire or smoke emergency inside a train coach",
    "a passenger who appears injured or unconscious", "a suspicious person or security incident inside a train",
    "a normal train coach with no visible issue",
]
CONFIDENCE_EXPLANATION = "Rule and model scores are signals for triage, not measured prediction accuracy."


@lru_cache(maxsize=1)
def _get_clip_pipeline():
    settings = get_settings()
    if not settings.enable_clip:
        return None
    try:
        from transformers import pipeline
        # Do not fetch weights at runtime; model files must already be local.
        return pipeline(
            "zero-shot-image-classification",
            model=settings.clip_model_id,
            model_kwargs={"local_files_only": True},
        )
    except Exception:
        return None


def _run_clip(image_path: Path) -> tuple[list[str], float, str]:
    model = _get_clip_pipeline()
    if model is None:
        return [], 0.0, "clip_not_enabled_or_unavailable"
    try:
        predictions = model(str(image_path), candidate_labels=VISION_CANDIDATES)
        top = predictions[:3]
        labels = [str(item["label"]) for item in top if item.get("label")]
        score = float(top[0]["score"]) if top else 0.0
        return labels, score, "clip_zero_shot"
    except Exception as exc:
        return [], 0.0, f"clip_error:{type(exc).__name__}"


def _limits(max_video_frames: int | None, max_text_chars: int | None, review_threshold: float | None):
    settings = get_settings()
    return (
        min(max(int(max_video_frames if max_video_frames is not None else settings.max_video_frames), 1), 12),
        min(max(int(max_text_chars if max_text_chars is not None else settings.max_ai_text_chars), 256), 30000),
        min(max(float(review_threshold if review_threshold is not None else settings.ai_review_threshold), 0.0), 1.0),
    )


def _prediction(classification: Classification, sources: list[str], model_scores: dict[str, float], threshold: float, has_media: bool) -> dict[str, Any]:
    if has_media and not sources:
        classification.confidence = min(classification.confidence, 0.20)
        classification.summary += " No readable or classifiable evidence was available; please review manually."
    manual_review = classification.confidence < threshold or classification.severity == "Critical"
    confidence_info = {
        "score": classification.confidence,
        "basis": "keyword_rule_heuristic",
        "model_scores": model_scores,
        "explanation": CONFIDENCE_EXPLANATION,
    }
    return {
        "category": classification.category,
        "subcategory": classification.subcategory,
        "severity": classification.severity,
        "priority_score": classification.priority_score,
        "department": classification.department,
        "summary": classification.summary,
        "confidence": classification.confidence,
        "confidence_info": confidence_info,
        "evidence_sources": sources,
        "manual_review_required": manual_review,
        "classification": classification,
    }


def analyse_media(
    path: Path | None,
    media_type: str,
    description: str = "",
    *,
    max_video_frames: int | None = None,
    max_text_chars: int | None = None,
    review_threshold: float | None = None,
) -> dict[str, Any]:
    """Analyze one attachment and description; optional model failures stay non-fatal."""
    settings = get_settings()
    frame_limit, text_limit, threshold = _limits(max_video_frames, max_text_chars, review_threshold)
    transcript, ocr_text = "", ""
    metadata: dict[str, Any] = {}
    vision_labels: list[str] = []
    vision_score = 0.0
    statuses: dict[str, str] = {"audio": "not_applicable", "ocr": "not_applicable", "vision": "not_applicable", "video": "not_applicable"}
    frame_paths: list[Path] = []

    try:
        if path and media_type == "image":
            metadata = extract_image_metadata(path)
            ocr_text, statuses["ocr"] = extract_ocr_text(path, settings.enable_ocr)
            vision_labels, vision_score, statuses["vision"] = _run_clip(path)
        elif path and media_type == "video":
            frame_paths, metadata = extract_video_frames(path, settings.enable_video_analysis, max_frames=frame_limit)
            statuses["video"] = metadata.get("frame_analysis", "unknown")
            frame_labels: list[str] = []
            frame_scores: list[float] = []
            frame_statuses: list[str] = []
            for frame in frame_paths[:frame_limit]:
                labels, score, status = _run_clip(frame)
                frame_labels.extend(labels[:2])
                frame_scores.append(score)
                frame_statuses.append(status)
            vision_labels = frame_labels
            vision_score = max(frame_scores, default=0.0)
            statuses["vision"] = "clip_zero_shot" if any(status == "clip_zero_shot" for status in frame_statuses) else (frame_statuses[-1] if frame_statuses else "no_frames")
            if frame_paths:
                ocr_text, statuses["ocr"] = extract_ocr_text(frame_paths[0], settings.enable_ocr)
            metadata["filename"] = path.name
        elif path and media_type == "audio":
            transcript, statuses["audio"] = transcribe_audio(path, settings.enable_whisper, settings.whisper_model_size)
            metadata = {"media_kind": "audio", "transcription_status": statuses["audio"]}

        text_evidence = " ".join(part for part in (description, transcript, ocr_text) if part).strip()[:text_limit]
        sources = []
        if description.strip():
            sources.append("description")
        if transcript.strip():
            sources.append("audio_transcript")
        if ocr_text.strip():
            sources.append("ocr_text")
        if vision_labels:
            sources.append("clip_image_labels" if media_type == "image" else "clip_video_frames")
        classification = classify_text(text_evidence, vision_labels=vision_labels)
        scores = {"clip_similarity": round(vision_score, 4)} if vision_labels else {}
        prediction = _prediction(classification, sources, scores, threshold, bool(path))
        method_parts = ["keyword_baseline"]
        if vision_labels:
            method_parts.append("clip")
        if transcript:
            method_parts.append("faster_whisper")
        if ocr_text:
            method_parts.append("ocr")
        return {
            **prediction,
            "transcript": transcript[:text_limit],
            "ocr_text": ocr_text[:text_limit],
            "metadata": metadata,
            "vision_labels": vision_labels[:12],
            "vision_score": vision_score,
            "evidence_statuses": statuses,
            "processing_notes": [f"{key}:{value}" for key, value in statuses.items() if value not in {"not_applicable", "clip_zero_shot", "pytesseract"}],
            "ai_method": "+".join(method_parts),
        }
    except Exception as exc:
        # Catch unexpected adapter issues per attachment and retain available text.
        classification = classify_text(description[:text_limit])
        sources = ["description"] if description.strip() else []
        prediction = _prediction(classification, sources, {}, threshold, bool(path))
        statuses["pipeline"] = f"error:{type(exc).__name__}"
        return {
            **prediction, "transcript": transcript, "ocr_text": ocr_text,
            "metadata": metadata, "vision_labels": vision_labels, "vision_score": vision_score,
            "evidence_statuses": statuses, "processing_notes": [statuses["pipeline"]],
            "ai_method": "keyword_baseline_fallback",
        }
    finally:
        for frame in frame_paths:
            try:
                frame.unlink(missing_ok=True)
            except OSError:
                pass


def analyse_evidence(
    description: str,
    attachments: Iterable[tuple[Path, str]],
    *,
    max_video_frames: int | None = None,
    max_text_chars: int | None = None,
    review_threshold: float | None = None,
) -> dict[str, Any]:
    """Combine text and a bounded list of image, audio, or video attachments."""
    _, text_limit, threshold = _limits(max_video_frames, max_text_chars, review_threshold)
    items = [
        analyse_media(path, media_type, "", max_video_frames=max_video_frames,
                      max_text_chars=text_limit, review_threshold=threshold)
        for path, media_type in attachments
    ]
    transcripts = [item["transcript"] for item in items if item["transcript"]]
    ocr_texts = [item["ocr_text"] for item in items if item["ocr_text"]]
    labels = [label for item in items for label in item["vision_labels"]]
    text_evidence = " ".join(part for part in [description, *transcripts, *ocr_texts] if part).strip()[:text_limit]
    sources = []
    if description.strip():
        sources.append("description")
    if transcripts:
        sources.append("audio_transcript")
    if ocr_texts:
        sources.append("ocr_text")
    if any("image" == item.get("metadata", {}).get("media_kind") and item["vision_labels"] for item in items):
        sources.append("clip_image_labels")
    if any("video" == item.get("metadata", {}).get("media_kind") and item["vision_labels"] for item in items):
        sources.append("clip_video_frames")
    classification = classify_text(text_evidence, vision_labels=labels)
    model_scores = {"clip_similarity_max": round(max((item["vision_score"] for item in items), default=0.0), 4)} if labels else {}
    prediction = _prediction(classification, sources, model_scores, threshold, bool(items))
    methods = {part for item in items for part in item["ai_method"].split("+")}
    if description.strip():
        methods.add("keyword_baseline")
    return {
        **prediction,
        "transcript": "\n".join(transcripts)[:text_limit],
        "ocr_text": "\n".join(ocr_texts)[:text_limit],
        "metadata": {"attachments": [item["metadata"] for item in items]},
        "vision_labels": labels[:12],
        "vision_score": max((item["vision_score"] for item in items), default=0.0),
        "evidence_statuses": [item["evidence_statuses"] for item in items],
        "processing_notes": [note for item in items for note in item["processing_notes"]],
        "ai_method": "+".join(sorted(methods or {"keyword_baseline"})),
    }
