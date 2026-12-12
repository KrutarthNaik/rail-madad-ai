"""Lazy, offline-first evidence extraction and rule-based complaint prediction."""

from functools import lru_cache
import hashlib
import importlib.util
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageOps

from app.config import get_settings
from app.services.audio import transcribe_audio
from app.services.classifier import Classification, classify_text
from app.services.media import (
    _resolve_tesseract_cmd,
    extract_image_metadata,
    extract_ocr_text,
    extract_video_frames,
)

VISION_CANDIDATES = [
    "a dirty train toilet or washroom",
    "garbage inside a train coach",
    "a damaged train seat or berth",
    "a broken train door or window",
    "an electrical fault in a train coach",
    "a train coach with no water supply",
    "a railway employee behaving rudely",
    "a security incident inside a train",
    "a food or catering complaint",
    "a medical emergency inside a train",
    "a fire or smoke emergency inside a train coach",
    "a passenger who appears injured or unconscious",
    "a suspicious person or security incident inside a train",
    "a normal train coach with no visible issue",
]

NORMAL_COACH_LABEL = "a normal train coach with no visible issue"
CRITICAL_VISION_LABELS = {
    "a fire or smoke emergency inside a train coach",
    "a passenger who appears injured or unconscious",
    "a security incident inside a train",
    "a suspicious person or security incident inside a train",
    "a medical emergency inside a train",
}
CLIP_MIN_SCORE = 0.18
CLIP_UNCERTAIN_CRITICAL_FLOOR = 0.14
CONFIDENCE_EXPLANATION = "Rule and model scores are signals for triage, not measured prediction accuracy."

_MAX_EVIDENCE_CACHE = 32
_EVIDENCE_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def clear_evidence_cache() -> None:
    """Clear the bounded in-process attachment evidence cache."""
    _EVIDENCE_CACHE.clear()


def get_ai_runtime_status() -> dict[str, bool]:
    """Report lightweight availability of optional AI libraries and binaries without loading weights."""
    has_torch = importlib.util.find_spec("torch") is not None
    has_transformers = importlib.util.find_spec("transformers") is not None
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    has_pytesseract = importlib.util.find_spec("pytesseract") is not None
    has_tesseract_bin = _resolve_tesseract_cmd(get_settings().tesseract_cmd) is not None
    has_opencv = importlib.util.find_spec("cv2") is not None
    return {
        "clip_ready": bool(has_torch and has_transformers),
        "whisper_ready": bool(has_whisper),
        "ocr_ready": bool(has_pytesseract and has_tesseract_bin),
        "video_ready": bool(has_opencv),
    }


@lru_cache(maxsize=2)
def _get_clip_pipeline(model_id: str, local_files_only: bool = True):
    try:
        import transformers
    except ImportError:
        return None, "transformers_not_installed"
    try:
        if hasattr(transformers, "CLIPModel") and hasattr(transformers, "CLIPProcessor"):
            if importlib.util.find_spec("torch") is None:
                return None, "torch_not_installed"
            processor = transformers.CLIPProcessor.from_pretrained(
                model_id,
                local_files_only=local_files_only,
            )
            model = transformers.CLIPModel.from_pretrained(
                model_id,
                local_files_only=local_files_only,
            )
            clf = transformers.pipeline(
                "zero-shot-image-classification",
                model=model,
                tokenizer=processor.tokenizer,
                image_processor=processor.image_processor,
                device=-1,
            )
            return clf, "ready"
        clf = transformers.pipeline(
            "zero-shot-image-classification",
            model=model_id,
            model_kwargs={"local_files_only": local_files_only},
        )
        return clf, "ready"
    except ImportError as exc:
        if "torch" in str(exc).lower():
            return None, "torch_not_installed"
        return None, f"clip_import_error:{type(exc).__name__}"
    except Exception as exc:
        return None, f"clip_model_unavailable:{type(exc).__name__}"


def _run_clip(image_path: Path) -> tuple[list[str], float, str]:
    settings = get_settings()
    if not settings.enable_clip:
        return [], 0.0, "clip_disabled"
    model, load_status = _get_clip_pipeline(settings.clip_model_id, settings.ai_local_files_only)
    if model is None:
        return [], 0.0, load_status
    try:
        with Image.open(image_path) as raw:
            rgb_image = ImageOps.exif_transpose(raw).convert("RGB")
        predictions = model(rgb_image, candidate_labels=VISION_CANDIDATES)
        if not predictions:
            return [], 0.0, "clip_empty_predictions"
        sorted_preds = sorted(
            (
                (str(item["label"]), float(item["score"]))
                for item in predictions
                if item.get("label") is not None and item.get("score") is not None
            ),
            key=lambda pair: pair[1],
            reverse=True,
        )
        if not sorted_preds:
            return [], 0.0, "clip_empty_predictions"

        top_label, top_score = sorted_preds[0]
        critical_hits = [(lbl, sc) for lbl, sc in sorted_preds if lbl in CRITICAL_VISION_LABELS]
        top_crit_label, top_crit_score = critical_hits[0] if critical_hits else ("", 0.0)

        if top_label == NORMAL_COACH_LABEL:
            if top_crit_score >= 0.22:
                return [top_crit_label], round(top_crit_score, 4), "clip_zero_shot_uncertain_critical"
            return [], round(top_score, 4), "clip_zero_shot_normal"

        kept = [
            lbl
            for lbl, sc in sorted_preds
            if lbl != NORMAL_COACH_LABEL and sc >= CLIP_MIN_SCORE and sc >= top_score * 0.55
        ][:2]

        if not kept:
            if top_crit_score >= CLIP_UNCERTAIN_CRITICAL_FLOOR:
                return [top_crit_label], round(top_crit_score, 4), "clip_zero_shot_uncertain_critical"
            return [], round(top_score, 4), "clip_low_confidence"

        if any(lbl in CRITICAL_VISION_LABELS for lbl in kept) and top_score < 0.35:
            return kept, round(top_score, 4), "clip_zero_shot_uncertain_critical"
        return kept, round(top_score, 4), "clip_zero_shot"
    except Exception as exc:
        return [], 0.0, f"clip_error:{type(exc).__name__}"


def _limits(max_video_frames: int | None, max_text_chars: int | None, review_threshold: float | None):
    settings = get_settings()
    return (
        min(max(int(max_video_frames if max_video_frames is not None else settings.max_video_frames), 1), 12),
        min(max(int(max_text_chars if max_text_chars is not None else settings.max_ai_text_chars), 256), 30000),
        min(max(float(review_threshold if review_threshold is not None else settings.ai_review_threshold), 0.0), 1.0),
    )


def _file_sha256(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size < 32:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _clone_evidence(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "media_type": item["media_type"],
        "transcript": item["transcript"],
        "ocr_text": item["ocr_text"],
        "metadata": dict(item["metadata"]),
        "vision_labels": list(item["vision_labels"]),
        "vision_score": item["vision_score"],
        "statuses": dict(item["statuses"]),
        "processing_notes": list(item["processing_notes"]),
    }


def _extract_attachment_evidence(path: Path | None, media_type: str, frame_limit: int, text_limit: int) -> dict[str, Any]:
    """Run modality-specific extractors once per unique attachment without running classification."""
    settings = get_settings()
    digest = _file_sha256(path) if path is not None else None
    cache_key: tuple[Any, ...] | None = None
    if digest is not None:
        cache_key = (
            digest,
            media_type,
            frame_limit,
            text_limit,
            settings.enable_clip,
            settings.clip_model_id,
            settings.enable_whisper,
            settings.whisper_model_size,
            settings.enable_ocr,
            settings.tesseract_cmd,
            settings.enable_video_analysis,
            settings.ai_local_files_only,
            id(extract_image_metadata),
            id(extract_ocr_text),
            id(_run_clip),
            id(transcribe_audio),
            id(extract_video_frames),
        )
        cached = _EVIDENCE_CACHE.get(cache_key)
        if cached is not None:
            return _clone_evidence(cached)

    transcript, ocr_text = "", ""
    metadata: dict[str, Any] = {}
    vision_labels: list[str] = []
    vision_score = 0.0
    statuses: dict[str, str] = {"audio": "not_applicable", "ocr": "not_applicable", "vision": "not_applicable", "video": "not_applicable"}
    frame_paths: list[Path] = []
    frame_parent_dir: Path | None = None

    try:
        if path and media_type == "image":
            metadata = extract_image_metadata(path)
            ocr_text, statuses["ocr"] = extract_ocr_text(path, settings.enable_ocr)
            vision_labels, vision_score, statuses["vision"] = _run_clip(path)
        elif path and media_type == "video":
            frame_paths, metadata = extract_video_frames(path, settings.enable_video_analysis, max_frames=frame_limit)
            statuses["video"] = metadata.get("frame_analysis", "unknown")
            if frame_paths and frame_paths[0].parent.name.startswith("rm_frames_"):
                frame_parent_dir = frame_paths[0].parent
            frame_labels: list[str] = []
            frame_scores: list[float] = []
            frame_statuses: list[str] = []
            for frame in frame_paths[:frame_limit]:
                labels, score, status = _run_clip(frame)
                frame_labels.extend(labels[:2])
                frame_scores.append(score)
                frame_statuses.append(status)
            # Preserve order while deduplicating repeated labels across sampled frames.
            vision_labels = list(dict.fromkeys(frame_labels))
            vision_score = max(frame_scores, default=0.0)
            if any(status == "clip_zero_shot_uncertain_critical" for status in frame_statuses):
                statuses["vision"] = "clip_zero_shot_uncertain_critical"
            elif any(status.startswith("clip_zero_shot") for status in frame_statuses):
                statuses["vision"] = "clip_zero_shot"
            elif any(status == "mock_clip" for status in frame_statuses):
                statuses["vision"] = "mock_clip"
            else:
                statuses["vision"] = frame_statuses[-1] if frame_statuses else "no_frames"
            if frame_paths:
                ocr_indices = [0] + ([len(frame_paths) // 2] if len(frame_paths) > 1 else [])
                ocr_parts: list[str] = []
                ocr_status = "not_applicable"
                for idx in ocr_indices:
                    text_chunk, ocr_status = extract_ocr_text(frame_paths[idx], settings.enable_ocr)
                    if text_chunk and text_chunk not in ocr_parts:
                        ocr_parts.append(text_chunk)
                ocr_text = " ".join(ocr_parts).strip()
                statuses["ocr"] = "pytesseract" if ocr_text else ocr_status
            metadata["filename"] = path.name
        elif path and media_type == "audio":
            transcript, statuses["audio"] = transcribe_audio(path, settings.enable_whisper, settings.whisper_model_size)
            metadata = {"media_kind": "audio", "transcription_status": statuses["audio"]}
    except Exception as exc:
        statuses["pipeline"] = f"error:{type(exc).__name__}"
    finally:
        for frame in frame_paths:
            try:
                frame.unlink(missing_ok=True)
            except OSError:
                pass
        if frame_parent_dir is not None:
            try:
                frame_parent_dir.rmdir()
            except OSError:
                pass

    ok_statuses = {"not_applicable", "clip_zero_shot", "clip_zero_shot_normal", "mock_clip", "pytesseract", "pytesseract_no_text", "sampled"}
    processing_notes = [f"{key}:{value}" for key, value in statuses.items() if value not in ok_statuses]

    extracted = {
        "media_type": media_type,
        "transcript": transcript[:text_limit],
        "ocr_text": ocr_text[:text_limit],
        "metadata": metadata,
        "vision_labels": vision_labels[:12],
        "vision_score": vision_score,
        "statuses": statuses,
        "processing_notes": processing_notes,
    }
    if cache_key is not None and "pipeline" not in statuses:
        if len(_EVIDENCE_CACHE) >= _MAX_EVIDENCE_CACHE:
            _EVIDENCE_CACHE.pop(next(iter(_EVIDENCE_CACHE)))
        _EVIDENCE_CACHE[cache_key] = _clone_evidence(extracted)
    return extracted


def _build_prediction(
    classification: Classification,
    sources: list[str],
    model_scores: dict[str, float],
    threshold: float,
    has_media: bool,
    models_used: list[str],
    fallback_used: bool,
    uncertain_vision_critical: bool,
) -> dict[str, Any]:
    if has_media and not sources:
        classification.confidence = min(classification.confidence, 0.20)
        classification.summary += " No readable or classifiable evidence was available; please review manually."

    has_text_source = any(src in {"description", "audio_transcript", "ocr_text"} for src in sources)
    uncertain_critical = classification.severity == "Critical" and (
        classification.confidence < threshold
        or uncertain_vision_critical
        or (not has_text_source and has_media)
        or (fallback_used and has_media)
    )
    if uncertain_critical and "Uncertain critical" not in classification.summary:
        classification.summary += " Uncertain critical signal — immediate human review required."

    manual_review = classification.confidence < threshold or classification.severity == "Critical"
    if uncertain_critical:
        review_reason = "uncertain_critical_requires_immediate_review"
    elif classification.severity == "Critical":
        review_reason = "critical_severity_requires_immediate_review"
    elif manual_review:
        review_reason = "low_confidence_or_unverified_media"
    else:
        review_reason = None

    confidence_info = {
        "score": classification.confidence,
        "basis": "keyword_rule_heuristic",
        "is_measured_accuracy": False,
        "inference_mode": "ai_assisted" if models_used else "rule_fallback",
        "models_used": models_used,
        "fallback_used": fallback_used,
        "uncertain_critical": uncertain_critical,
        "immediate_human_review": classification.severity == "Critical",
        "review_reason": review_reason,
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


def _collect_models_used(items: list[dict[str, Any]]) -> tuple[list[str], bool, bool]:
    models_used: set[str] = set()
    fallback_used = not items
    uncertain_vision_critical = False
    for item in items:
        statuses = item["statuses"]
        if item["vision_labels"] or str(statuses.get("vision", "")).startswith("clip_zero_shot"):
            models_used.add("clip")
        if statuses.get("vision") == "clip_zero_shot_uncertain_critical":
            uncertain_vision_critical = True
        if item["transcript"]:
            models_used.add("faster_whisper")
        if item["ocr_text"]:
            models_used.add("ocr")
        if "pipeline" in statuses:
            fallback_used = True
        for key in ("audio", "ocr", "vision", "video"):
            val = str(statuses.get(key, "not_applicable"))
            if val not in {"not_applicable", "clip_zero_shot", "clip_zero_shot_normal", "clip_zero_shot_uncertain_critical", "mock_clip", "pytesseract", "pytesseract_no_text", "sampled"} and not val.startswith("faster-whisper") and not val.startswith("mock_"):
                fallback_used = True
    if not models_used and items:
        fallback_used = True
    return sorted(models_used), fallback_used, uncertain_vision_critical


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
    frame_limit, text_limit, threshold = _limits(max_video_frames, max_text_chars, review_threshold)
    item = _extract_attachment_evidence(path, media_type, frame_limit, text_limit) if path else {
        "media_type": media_type,
        "transcript": "",
        "ocr_text": "",
        "metadata": {},
        "vision_labels": [],
        "vision_score": 0.0,
        "statuses": {"audio": "not_applicable", "ocr": "not_applicable", "vision": "not_applicable", "video": "not_applicable"},
        "processing_notes": [],
    }
    text_evidence = " ".join(part for part in (description, item["transcript"], item["ocr_text"]) if part).strip()[:text_limit]
    sources: list[str] = []
    if description.strip():
        sources.append("description")
    if item["transcript"].strip():
        sources.append("audio_transcript")
    if item["ocr_text"].strip():
        sources.append("ocr_text")
    if item["vision_labels"]:
        sources.append("clip_image_labels" if media_type == "image" else "clip_video_frames")

    classification = classify_text(text_evidence, vision_labels=item["vision_labels"])
    scores = {"clip_similarity": round(item["vision_score"], 4)} if item["vision_labels"] else {}
    models_used, fallback_used, uncertain_vision_critical = _collect_models_used([item] if path else [])
    prediction = _build_prediction(
        classification,
        sources,
        scores,
        threshold,
        bool(path),
        models_used,
        fallback_used,
        uncertain_vision_critical,
    )
    if models_used:
        ai_method = "+".join(["keyword_baseline", *models_used])
    elif path:
        ai_method = "keyword_baseline_fallback"
    else:
        ai_method = "keyword_baseline"
    return {
        **prediction,
        "transcript": item["transcript"],
        "ocr_text": item["ocr_text"],
        "metadata": item["metadata"],
        "vision_labels": item["vision_labels"],
        "vision_score": item["vision_score"],
        "evidence_statuses": item["statuses"],
        "processing_notes": item["processing_notes"],
        "ai_method": ai_method,
    }


def analyse_evidence(
    description: str,
    attachments: Iterable[tuple[Path, str]],
    *,
    max_video_frames: int | None = None,
    max_text_chars: int | None = None,
    review_threshold: float | None = None,
) -> dict[str, Any]:
    """Combine text and a bounded list of image, audio, or video attachments."""
    frame_limit, text_limit, threshold = _limits(max_video_frames, max_text_chars, review_threshold)
    items = [_extract_attachment_evidence(path, media_type, frame_limit, text_limit) for path, media_type in attachments]

    transcripts = [item["transcript"] for item in items if item["transcript"]]
    ocr_texts = [item["ocr_text"] for item in items if item["ocr_text"]]
    labels = list(dict.fromkeys(label for item in items for label in item["vision_labels"]))
    text_evidence = " ".join(part for part in [description, *transcripts, *ocr_texts] if part).strip()[:text_limit]

    sources: list[str] = []
    if description.strip():
        sources.append("description")
    if transcripts:
        sources.append("audio_transcript")
    if ocr_texts:
        sources.append("ocr_text")
    if any(item["media_type"] == "image" and item["vision_labels"] for item in items):
        sources.append("clip_image_labels")
    if any(item["media_type"] == "video" and item["vision_labels"] for item in items):
        sources.append("clip_video_frames")

    classification = classify_text(text_evidence, vision_labels=labels)
    model_scores = {"clip_similarity_max": round(max((item["vision_score"] for item in items), default=0.0), 4)} if labels else {}
    models_used, fallback_used, uncertain_vision_critical = _collect_models_used(items)
    prediction = _build_prediction(
        classification,
        sources,
        model_scores,
        threshold,
        bool(items),
        models_used,
        fallback_used,
        uncertain_vision_critical,
    )
    if models_used:
        ai_method = "+".join(["keyword_baseline", *models_used])
    elif items:
        ai_method = "keyword_baseline_fallback"
    else:
        ai_method = "keyword_baseline"
    return {
        **prediction,
        "transcript": "\n".join(transcripts)[:text_limit],
        "ocr_text": "\n".join(ocr_texts)[:text_limit],
        "metadata": {"attachments": [item["metadata"] for item in items]},
        "vision_labels": labels[:12],
        "vision_score": max((item["vision_score"] for item in items), default=0.0),
        "evidence_statuses": [item["statuses"] for item in items],
        "processing_notes": [note for item in items for note in item["processing_notes"]],
        "ai_method": ai_method,
    }
