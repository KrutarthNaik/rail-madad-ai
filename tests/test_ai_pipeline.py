from io import BytesIO
from pathlib import Path
import sys
import types
import wave

from PIL import Image

from app.services import ai_pipeline, audio, media
from app.services.chatbot import reply_to_passenger
from app.services.classifier import classify_text


def _make_png(path, color="white"):
    buffer = BytesIO()
    Image.new("RGB", (8, 8), color).save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())


def _make_wav(path):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x01\x00" * 1600)


def test_text_prediction_reports_heuristic_basis_and_sources():
    ai_pipeline.clear_evidence_cache()
    result = ai_pipeline.analyse_evidence("The washroom is dirty and smells bad", [])

    assert result["category"] == "Cleanliness"
    assert result["evidence_sources"] == ["description"]
    assert result["confidence_info"]["basis"] == "keyword_rule_heuristic"
    assert result["confidence_info"]["is_measured_accuracy"] is False
    assert result["confidence_info"]["inference_mode"] == "rule_fallback"
    assert result["confidence_info"]["fallback_used"] is True
    assert "not measured prediction accuracy" in result["confidence_info"]["explanation"]


def test_image_combines_mocked_ocr_and_clip_without_loading_models(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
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
    assert result["confidence_info"]["inference_mode"] == "ai_assisted"
    assert set(result["confidence_info"]["models_used"]) == {"clip", "ocr"}
    assert result["confidence_info"]["fallback_used"] is False


def test_audio_uses_mocked_transcript_and_marks_audio_source(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
    audio_file = tmp_path / "complaint.wav"
    audio_file.write_bytes(b"mock")
    monkeypatch.setattr(ai_pipeline, "transcribe_audio", lambda *_args: ("There is no water in the washroom", "mock_whisper"))

    result = ai_pipeline.analyse_evidence("", [(audio_file, "audio")])

    assert result["category"] == "Water Supply"
    assert result["transcript"] == "There is no water in the washroom"
    assert "audio_transcript" in result["evidence_sources"]
    assert result["confidence_info"]["inference_mode"] == "ai_assisted"
    assert "faster_whisper" in result["confidence_info"]["models_used"]


def test_video_caps_mocked_frame_analysis_and_removes_temporary_frames(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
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
    assert result["confidence_info"]["uncertain_critical"] is True
    assert result["confidence_info"]["immediate_human_review"] is True
    assert "clip_video_frames" in result["evidence_sources"]
    assert all(not frame.exists() for frame in frames[:2])


def test_unavailable_optional_models_fall_back_to_manual_review(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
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
    assert result["confidence_info"]["inference_mode"] == "rule_fallback"
    assert result["confidence_info"]["fallback_used"] is True
    assert result["ai_method"] == "keyword_baseline_fallback"


def test_visual_critical_label_escalates_severity():
    result = classify_text("", ["a passenger who appears unconscious"])

    assert result.severity == "Critical"
    assert result.category == "Medical Assistance"


def test_clip_reads_decoded_image_pixels_and_ignores_adversarial_filename(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
    ai_pipeline._get_clip_pipeline.cache_clear()
    adversarial = tmp_path / "fire_smoke_dirty_toilet_theft.png"
    _make_png(adversarial, "white")

    seen_inputs = []

    def fake_clip_model(image_obj, candidate_labels):
        seen_inputs.append(image_obj)
        return [
            {"label": "a normal train coach with no visible issue", "score": 0.78},
            {"label": "a dirty train toilet or washroom", "score": 0.12},
            {"label": "a security incident inside a train", "score": 0.10},
        ]

    monkeypatch.setattr(ai_pipeline, "_get_clip_pipeline", lambda *_args: (fake_clip_model, "ready"))
    monkeypatch.setattr(ai_pipeline.get_settings(), "enable_clip", True)
    monkeypatch.setattr(ai_pipeline, "extract_ocr_text", lambda *_args: ("", "pytesseract_no_text"))

    result = ai_pipeline.analyse_evidence("", [(adversarial, "image")])

    assert len(seen_inputs) == 1
    assert isinstance(seen_inputs[0], Image.Image)
    assert result["vision_labels"] == []
    assert result["category"] == "Other"
    assert result["manual_review_required"] is True


def test_audio_adapter_lazy_caches_retries_without_vad_and_combines_text(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
    audio._get_whisper_model.cache_clear()
    wav_file = tmp_path / "voice.wav"
    _make_wav(wav_file)

    init_calls = []
    vad_flags = []

    class FakeWhisperModel:
        def __init__(self, model_size, device="cpu", compute_type="int8", local_files_only=True):
            init_calls.append((model_size, local_files_only))

        def transcribe(self, _path, task="translate", vad_filter=True):
            vad_flags.append(vad_filter)
            info = types.SimpleNamespace(language="hi")
            if vad_filter:
                return [], info
            return [
                types.SimpleNamespace(text="No water", no_speech_prob=0.1),
                types.SimpleNamespace(text="noise", no_speech_prob=0.95),
                types.SimpleNamespace(text="in the drinking water tap", no_speech_prob=0.15),
            ], info

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(ai_pipeline.get_settings(), "enable_whisper", True)

    result = ai_pipeline.analyse_evidence("Coach B2 urgent issue.", [(wav_file, "audio")])
    transcript2, status2 = audio.transcribe_audio(wav_file, enabled=True, model_size="base")

    assert len(init_calls) == 1
    assert vad_flags[:2] == [True, False]
    assert result["transcript"] == "No water in the drinking water tap"
    assert result["category"] == "Water Supply"
    assert set(result["evidence_sources"]) == {"description", "audio_transcript"}
    assert transcript2 == "No water in the drinking water tap"
    assert status2 == "faster-whisper-to-English:hi"


def test_evidence_cache_avoids_repeated_inference_across_calls(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
    img = tmp_path / "evidence.png"
    _make_png(img, "blue")

    ocr_calls = 0
    clip_calls = 0

    def fake_ocr(_path, _enabled):
        nonlocal ocr_calls
        ocr_calls += 1
        return "no water in tap", "pytesseract"

    def fake_clip(_path):
        nonlocal clip_calls
        clip_calls += 1
        return ["a train coach with no water supply"], 0.82, "clip_zero_shot"

    monkeypatch.setattr(ai_pipeline, "extract_ocr_text", fake_ocr)
    monkeypatch.setattr(ai_pipeline, "_run_clip", fake_clip)

    first = ai_pipeline.analyse_evidence("", [(img, "image")])
    second = ai_pipeline.analyse_evidence("Coach B2 washroom", [(img, "image")])

    assert ocr_calls == 1
    assert clip_calls == 1
    assert first["category"] == "Water Supply"
    assert second["category"] == "Water Supply"
    assert set(second["evidence_sources"]) == {"description", "ocr_text", "clip_image_labels"}


def test_video_frame_extractor_samples_deduplicates_and_cleans_temp_dir(tmp_path, monkeypatch):
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 16)

    fake_frames = [0, 0, 240, 240]

    class FakeDiff:
        def __init__(self, value):
            self.value = value

        def mean(self):
            return self.value

    class FakeCapture:
        def __init__(self, _path):
            self.pos = 0
            self.released = False

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == 5:  # CAP_PROP_FPS
                return 2.0
            if prop == 7:  # CAP_PROP_FRAME_COUNT
                return len(fake_frames)
            return 0.0

        def set(self, prop, value):
            if prop == 1:  # CAP_PROP_POS_FRAMES
                self.pos = int(value)

        def read(self):
            if 0 <= self.pos < len(fake_frames):
                frame = fake_frames[self.pos]
                self.pos += 1
                return True, frame
            return False, None

        def release(self):
            self.released = True

    fake_cv2 = types.SimpleNamespace(
        CAP_PROP_FPS=5,
        CAP_PROP_FRAME_COUNT=7,
        CAP_PROP_POS_FRAMES=1,
        COLOR_BGR2GRAY=6,
        INTER_AREA=3,
        VideoCapture=FakeCapture,
        cvtColor=lambda img, _code: img,
        resize=lambda img, _size, interpolation=None: img,
        absdiff=lambda a, b: FakeDiff(abs(a - b)),
        imwrite=lambda out_path, _img: Path(out_path).write_bytes(b"jpg") > 0,
    )
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)

    paths, info = media.extract_video_frames(video, enabled=True, max_frames=4)
    assert info["frame_analysis"] == "sampled"
    assert len(paths) == 2  # Deduplicated near-identical frames
    assert all(p.parent != tmp_path for p in paths)
    for p in paths:
        p.unlink(missing_ok=True)
    paths[0].parent.rmdir()


def test_emergency_chatbot_places_safety_instructions_before_missing_details():
    response = reply_to_passenger("Someone has chest pain and breathing difficulty", train_number=None, coach_number=None)

    assert response["is_emergency"] is True
    assert response["detected_severity"] == "Critical"
    assert response["missing_details"] == ["train number", "coach number"]
    reply_lower = response["reply"].lower()
    assert "139" in reply_lower or "emergency" in reply_lower
    assert reply_lower.index("immediately") < reply_lower.index("train number")


def test_uncertain_critical_signal_flags_immediate_human_review(tmp_path, monkeypatch):
    ai_pipeline.clear_evidence_cache()
    image = tmp_path / "blurry.png"
    _make_png(image, "gray")
    monkeypatch.setattr(ai_pipeline, "extract_image_metadata", lambda _path: {"media_kind": "image"})
    monkeypatch.setattr(ai_pipeline, "extract_ocr_text", lambda *_args: ("", "pytesseract_no_text"))
    monkeypatch.setattr(
        ai_pipeline,
        "_run_clip",
        lambda _path: (["a fire or smoke emergency inside a train coach"], 0.24, "clip_zero_shot_uncertain_critical"),
    )

    result = ai_pipeline.analyse_evidence("", [(image, "image")])

    assert result["severity"] == "Critical"
    assert result["manual_review_required"] is True
    assert result["confidence_info"]["uncertain_critical"] is True
    assert result["confidence_info"]["immediate_human_review"] is True
    assert result["confidence_info"]["review_reason"] == "uncertain_critical_requires_immediate_review"

