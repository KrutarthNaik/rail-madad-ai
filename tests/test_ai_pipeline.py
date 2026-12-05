from app.services import ai_pipeline


def test_text_prediction_reports_heuristic_basis_and_sources():
    result = ai_pipeline.analyse_evidence("The washroom is dirty and smells bad", [])

    assert result["category"] == "Cleanliness"
    assert result["evidence_sources"] == ["description"]
    assert result["confidence_info"]["basis"] == "keyword_rule_heuristic"
    assert "not measured prediction accuracy" in result["confidence_info"]["explanation"]


def test_image_combines_mocked_ocr_and_clip_without_loading_models(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"mock")
    monkeypatch.setattr(ai_pipeline, "extract_image_metadata", lambda _path: {"media_kind": "image"})
    monkeypatch.setattr(ai_pipeline, "extract_ocr_text", lambda *_args: ("water tap is dry", "pytesseract"))
    monkeypatch.setattr(ai_pipeline, "_run_clip", lambda _path: (["a train coach with no water supply"], 0.91, "mock_clip"))

    result = ai_pipeline.analyse_evidence("", [(image, "image")])

    assert result["category"] == "Water Supply"
    assert set(result["evidence_sources"]) == {"ocr_text", "clip_image_labels"}
    assert result["confidence_info"]["model_scores"] == {"clip_similarity_max": 0.91}
    assert result["confidence_info"]["basis"] == "keyword_rule_heuristic"


def test_audio_uses_mocked_transcript_and_marks_audio_source(tmp_path, monkeypatch):
    audio = tmp_path / "complaint.wav"
    audio.write_bytes(b"mock")
    monkeypatch.setattr(ai_pipeline, "transcribe_audio", lambda *_args: ("There is no water in the washroom", "mock_whisper"))

    result = ai_pipeline.analyse_evidence("", [(audio, "audio")])

    assert result["category"] == "Water Supply"
    assert result["transcript"] == "There is no water in the washroom"
    assert "audio_transcript" in result["evidence_sources"]


def test_video_caps_mocked_frame_analysis_and_removes_temporary_frames(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mock")
    frames = []
    for number in range(4):
        frame = tmp_path / f"frame-{number}.jpg"
        frame.write_bytes(b"frame")
        frames.append(frame)
    calls = []

    def fake_frames(_path, _enabled, max_frames):
        assert max_frames == 2
        return frames[:max_frames], {"media_kind": "video", "frame_analysis": "sampled"}

    def fake_clip(path):
        calls.append(path)
        return ["a fire or smoke emergency inside a train coach"], 0.88, "mock_clip"

    monkeypatch.setattr(ai_pipeline, "extract_video_frames", fake_frames)
    monkeypatch.setattr(ai_pipeline, "_run_clip", fake_clip)
    monkeypatch.setattr(ai_pipeline, "extract_ocr_text", lambda *_args: ("", "mock_ocr"))

    result = ai_pipeline.analyse_evidence("", [(video, "video")], max_video_frames=2)

    assert len(calls) == 2
    assert result["category"] == "Security"
    assert result["severity"] == "Critical"
    assert result["manual_review_required"] is True
    assert "clip_video_frames" in result["evidence_sources"]
    assert all(not frame.exists() for frame in frames[:2])


def test_unavailable_optional_models_fall_back_to_manual_review(tmp_path, monkeypatch):
    image = tmp_path / "opaque.png"
    image.write_bytes(b"mock")
    monkeypatch.setattr(ai_pipeline, "extract_image_metadata", lambda _path: {"media_kind": "image"})
    monkeypatch.setattr(ai_pipeline, "extract_ocr_text", lambda *_args: ("", "not_installed"))
    monkeypatch.setattr(ai_pipeline, "_run_clip", lambda _path: ([], 0.0, "clip_not_enabled_or_unavailable"))

    result = ai_pipeline.analyse_evidence("", [(image, "image")])

    assert result["category"] == "Other"
    assert result["manual_review_required"] is True
    assert result["confidence"] <= 0.20
    assert result["confidence_info"]["model_scores"] == {}


def test_visual_critical_label_escalates_severity():
    from app.services.classifier import classify_text

    result = classify_text("", ["a passenger who appears unconscious"])

    assert result.severity == "Critical"
    assert result.category == "Medical Assistance"
