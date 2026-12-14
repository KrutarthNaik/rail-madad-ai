from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import Complaint, StaffUser
from app.security import _rate_limit_events, hash_password


@pytest.fixture
def chatbot_env(monkeypatch):
    _rate_limit_events.clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    @asynccontextmanager
    async def no_lifespan(_app):
        yield

    monkeypatch.setattr(main.settings, "session_secret", "test-chatbot-session-secret-123456")
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add(
        StaffUser(
            username="elec_staff",
            password_hash=hash_password("staff-password-123"),
            role="staff",
            department="Electrical",
            available=True,
        )
    )
    db.commit()
    db.close()

    try:
        yield main.app, testing_session
    finally:
        main.app.dependency_overrides.clear()


def _register_passenger(app, email: str) -> TestClient:
    client = TestClient(app)
    res = client.post(
        "/api/passenger/register",
        json={"email": email, "password": "passenger-password-123"},
    )
    assert res.status_code == 201
    return client


def test_chatbot_requires_authenticated_passenger(chatbot_env):
    app, _ = chatbot_env
    anon = TestClient(app)
    res = anon.post("/api/chatbot", json={"message": "the fan is not working"})
    assert res.status_code == 401


def test_fan_complaint_followed_by_valid_train_and_coach(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax1@example.com")

    first = client.post("/api/chatbot", json={"message": "the fan is not working"})
    assert first.status_code == 200
    d1 = first.json()
    cid = d1["conversation_id"]
    assert cid
    assert d1["detected_category"] == "Electrical"
    assert d1["suggested_department"] == "Electrical"
    assert d1["stage"] == "collect_journey"
    assert set(d1["missing_details"]) == {"train number", "coach number"}

    second = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "Train number is 12951 and coach is B2"},
    )
    assert second.status_code == 200
    d2 = second.json()
    assert d2["conversation_id"] == cid
    assert d2["detected_category"] == "Electrical"
    assert d2["suggested_department"] == "Electrical"
    assert d2["collected"]["train_number"] == "12951"
    assert d2["collected"]["coach_number"] == "B2"
    assert d2["missing_details"] == []
    assert d2["invalid_fields"] == {}
    assert d2["stage"] == "await_confirmation"
    assert d2["submission_status"] == "ready_to_confirm"


def test_fan_complaint_with_invalid_train_and_valid_coach_preserves_coach_and_category(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax2@example.com")

    first = client.post("/api/chatbot", json={"message": "the fan is not working"}).json()
    cid = first["conversation_id"]

    second = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "train number is 4574758 and coach is B2"},
    )
    assert second.status_code == 200
    d2 = second.json()
    assert d2["detected_category"] == "Electrical"
    assert d2["suggested_department"] == "Electrical"
    assert d2["collected"]["coach_number"] == "B2"
    assert d2["collected"]["train_number"] is None
    assert "train_number" in d2["invalid_fields"]
    assert "coach number" not in d2["missing_details"]
    assert d2["stage"] == "collect_journey"
    assert "train number" in d2["reply"].lower()
    assert "coach" not in d2["missing_details"]

    # Supplying only the valid train number completes journey details without re-asking for coach
    d3 = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "12951"},
    ).json()
    assert d3["detected_category"] == "Electrical"
    assert d3["collected"]["train_number"] == "12951"
    assert d3["collected"]["coach_number"] == "B2"
    assert d3["invalid_fields"] == {}
    assert d3["missing_details"] == []
    assert d3["stage"] == "await_confirmation"


def test_train_and_coach_in_separate_messages_and_coach_before_train(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax3@example.com")

    # Case A: Train first, then coach
    c1 = client.post("/api/chatbot", json={"message": "AC is not cooling"}).json()["conversation_id"]
    after_train = client.post("/api/chatbot", json={"conversation_id": c1, "message": "Train 12951"}).json()
    assert after_train["detected_category"] == "Electrical"
    assert after_train["collected"]["train_number"] == "12951"
    assert after_train["missing_details"] == ["coach number"]
    assert "coach" in after_train["reply"].lower()
    assert "train number" not in after_train["reply"].lower()

    after_coach = client.post("/api/chatbot", json={"conversation_id": c1, "message": "My coach is S4"}).json()
    assert after_coach["detected_category"] == "Electrical"
    assert after_coach["collected"]["train_number"] == "12951"
    assert after_coach["collected"]["coach_number"] == "S4"
    assert after_coach["missing_details"] == []
    assert after_coach["stage"] == "await_confirmation"

    # Case B: Coach before train (new conversation)
    c2 = client.post(
        "/api/chatbot",
        json={"action": "new_complaint", "message": "charging socket broken"},
    ).json()["conversation_id"]
    coach_first = client.post("/api/chatbot", json={"conversation_id": c2, "message": "Coach no. A1"}).json()
    assert coach_first["detected_category"] == "Electrical"
    assert coach_first["collected"]["coach_number"] == "A1"
    assert coach_first["missing_details"] == ["train number"]
    assert "train" in coach_first["reply"].lower()

    train_second = client.post("/api/chatbot", json={"conversation_id": c2, "message": "12951"}).json()
    assert train_second["detected_category"] == "Electrical"
    assert train_second["collected"]["train_number"] == "12951"
    assert train_second["collected"]["coach_number"] == "A1"
    assert train_second["stage"] == "await_confirmation"


def test_journey_correction_and_preservation_of_electrical_classification(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax4@example.com")

    cid = client.post("/api/chatbot", json={"message": "the fan is not working"}).json()["conversation_id"]
    step2 = client.post("/api/chatbot", json={"conversation_id": cid, "message": "12951 B2"}).json()
    assert step2["detected_category"] == "Electrical"
    assert step2["collected"]["train_number"] == "12951"
    assert step2["collected"]["coach_number"] == "B2"
    assert step2["stage"] == "await_confirmation"

    # Correction to coach + extra seat detail should not reclassify as Other or re-ask train/coach
    corrected = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "Actually my coach is B3 and seat 24"},
    ).json()
    assert corrected["detected_category"] == "Electrical"
    assert corrected["suggested_department"] == "Electrical"
    assert corrected["collected"]["train_number"] == "12951"
    assert corrected["collected"]["coach_number"] == "B3"
    assert corrected["collected"]["seat_number"] == "24"
    assert corrected["missing_details"] == []
    assert corrected["stage"] == "await_confirmation"


def test_critical_emergency_guidance_and_never_downgraded(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax5@example.com")

    first = client.post("/api/chatbot", json={"message": "there is fire and smoke in coach"}).json()
    cid = first["conversation_id"]
    assert first["is_emergency"] is True
    assert first["detected_severity"] == "Critical"
    reply_lower = first["reply"].lower()
    assert "139" in reply_lower or "immediately" in reply_lower
    assert reply_lower.index("immediately") < reply_lower.index("train")

    follow = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "train 12951 coach b2"},
    ).json()
    assert follow["detected_severity"] == "Critical"
    assert follow["is_emergency"] is True
    assert follow["collected"]["train_number"] == "12951"
    assert follow["collected"]["coach_number"] == "B2"


def test_conversation_isolation_between_passengers(chatbot_env):
    app, _ = chatbot_env
    pax_a = _register_passenger(app, "paxa@example.com")
    pax_b = _register_passenger(app, "paxb@example.com")

    a_res = pax_a.post("/api/chatbot", json={"message": "the fan is not working"}).json()
    a_cid = a_res["conversation_id"]

    # Passenger B cannot hijack or read Passenger A's conversation_id
    hijack = pax_b.post("/api/chatbot", json={"conversation_id": a_cid, "message": "12951 B2"})
    assert hijack.status_code == 404

    # Passenger B starting their own conversation does not see Passenger A's description
    b_res = pax_b.post("/api/chatbot", json={"message": "train 12951 coach b2"}).json()
    assert b_res["conversation_id"] != a_cid
    assert b_res["collected"]["description"] in ("", None)
    assert b_res["stage"] == "collect_description"


def test_start_new_complaint_resets_conversation(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax6@example.com")

    first = client.post("/api/chatbot", json={"message": "the fan is not working"}).json()
    c1 = first["conversation_id"]
    client.post("/api/chatbot", json={"conversation_id": c1, "message": "12951 B2"})

    reset = client.post(
        "/api/chatbot",
        json={"conversation_id": c1, "action": "new_complaint"},
    ).json()
    assert reset["conversation_id"] != c1
    assert reset["stage"] == "collect_description"
    assert reset["collected"]["train_number"] is None
    assert reset["collected"]["coach_number"] is None
    assert not reset["collected"]["description"]


def test_confirmation_submission_and_duplicate_prevention(chatbot_env):
    app, testing_session = chatbot_env
    client = _register_passenger(app, "pax7@example.com")

    cid = client.post("/api/chatbot", json={"message": "the fan is not working"}).json()["conversation_id"]
    ready = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "Train 12951 coach B2"},
    ).json()
    assert ready["stage"] == "await_confirmation"
    assert ready["complaint_id"] is None

    # DB still has zero complaints before explicit confirmation
    db = testing_session()
    assert db.query(Complaint).count() == 0
    db.close()

    confirm1 = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "action": "confirm"},
    )
    assert confirm1.status_code == 200
    d_sub = confirm1.json()
    assert d_sub["stage"] == "submitted"
    assert d_sub["submission_status"] == "submitted"
    complaint_id = d_sub["complaint_id"]
    assert complaint_id and complaint_id.startswith("RM-")

    # Verify persisted record through existing tracking API & DB
    tracked = client.get(f"/api/complaints/{complaint_id}")
    assert tracked.status_code == 200
    t_json = tracked.json()
    assert t_json["category"] == "Electrical"
    db = testing_session()
    row = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).one()
    assert row.train_number == "12951"
    assert row.coach_number == "B2"
    db.close()

    # Second confirmation (action or text) on same conversation must not create duplicate DB complaint
    confirm2 = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "action": "confirm"},
    )
    assert confirm2.status_code == 200
    assert confirm2.json()["complaint_id"] == complaint_id

    confirm3 = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "yes confirm"},
    )
    assert confirm3.status_code == 200
    assert confirm3.json()["complaint_id"] == complaint_id

    db = testing_session()
    assert db.query(Complaint).count() == 1
    db.close()


def test_greeting_help_gratitude_and_out_of_scope_without_forcing_journey(chatbot_env):
    app, testing_session = chatbot_env
    client = _register_passenger(app, "pax8@example.com")

    greet = client.post("/api/chatbot", json={"message": "Namaste"}).json()
    assert greet["intent"] == "greeting"
    assert greet["stage"] == "collect_description"
    assert "train" not in greet["reply"].lower() or "step by step" in greet["reply"].lower()
    cid = greet["conversation_id"]

    how_to = client.post("/api/chatbot", json={"conversation_id": cid, "message": "How do I register a complaint?"}).json()
    assert how_to["intent"] == "app_usage_help"
    assert "report an issue" in how_to["reply"].lower()
    assert how_to["collected"]["description"] in ("", None)
    assert how_to["stage"] == "collect_description"

    oos = client.post("/api/chatbot", json={"conversation_id": cid, "message": "What is the weather in Mumbai today?"}).json()
    assert oos["intent"] == "unsupported_out_of_scope"
    assert "rail madad" in oos["reply"].lower()
    assert oos["collected"]["description"] in ("", None)

    thanks = client.post("/api/chatbot", json={"conversation_id": cid, "message": "Shukriya!"}).json()
    assert thanks["intent"] == "gratitude_closing"
    assert "welcome" in thanks["reply"].lower()

    db = testing_session()
    assert db.query(Complaint).count() == 0
    db.close()


def test_inline_coach_hinglish_seat_correction_and_cancel_draft(chatbot_env):
    app, testing_session = chatbot_env
    client = _register_passenger(app, "pax9@example.com")

    # Inline coach inside problem description ("The fan in B3 is not working")
    res1 = client.post("/api/chatbot", json={"message": "The fan in B3 is not working."}).json()
    cid = res1["conversation_id"]
    assert res1["detected_category"] == "Electrical"
    assert res1["collected"]["coach_number"] == "B3"
    assert res1["missing_details"] == ["train number"]

    # Correction phrased naturally + seat extraction
    res2 = client.post(
        "/api/chatbot",
        json={"conversation_id": cid, "message": "Actually change my coach to A1 and my seat is 45"},
    ).json()
    assert res2["detected_category"] == "Electrical"
    assert res2["collected"]["coach_number"] == "A1"
    assert res2["collected"]["seat_number"] == "45"
    assert res2["missing_details"] == ["train number"]

    # Gratitude during an active draft must preserve context instead of overwriting description
    res3 = client.post("/api/chatbot", json={"conversation_id": cid, "message": "Thank you"}).json()
    assert res3["intent"] == "gratitude_closing"
    assert res3["collected"]["coach_number"] == "A1"
    assert res3["collected"]["description"] == "The fan in B3 is not working."

    # Cancel draft resets unsent fields without affecting DB
    cancelled = client.post("/api/chatbot", json={"conversation_id": cid, "action": "cancel"}).json()
    assert cancelled["intent"] == "cancel_draft"
    assert cancelled["submission_status"] == "cancelled"
    assert cancelled["collected"]["description"] is None
    assert cancelled["collected"]["coach_number"] is None

    # Hinglish complaint phrasing
    hinglish = client.post(
        "/api/chatbot",
        json={"action": "new_complaint", "message": "Coach B2 mein pankha nahi chal raha"},
    ).json()
    assert hinglish["detected_category"] == "Electrical"
    assert hinglish["collected"]["coach_number"] == "B2"

    db = testing_session()
    assert db.query(Complaint).count() == 0
    db.close()


def test_status_eta_reopen_multiple_complaint_ambiguity_and_isolation(chatbot_env):
    app, _ = chatbot_env
    pax_a = _register_passenger(app, "pax_track_a@example.com")
    pax_b = _register_passenger(app, "pax_track_b@example.com")

    # Passenger B with zero complaints gets clear no-complaints reply
    none_res = pax_b.post("/api/chatbot", json={"message": "Where is my complaint?"}).json()
    assert none_res["intent"] == "complaint_status_enquiry"
    assert "no submitted complaints" in none_res["reply"].lower()

    # Submit two complaints for Passenger A
    c1_res = pax_a.post(
        "/api/complaints",
        data={"description": "Washroom tap has no water", "train_number": "12951", "coach_number": "B1"},
    ).json()
    c2_res = pax_a.post(
        "/api/complaints",
        data={"description": "Overhead light flickering", "train_number": "12952", "coach_number": "A2"},
    ).json()
    cid1 = c1_res["complaint_id"]
    cid2 = c2_res["complaint_id"]

    # Ambiguity when asking without specifying ID
    amb = pax_a.post("/api/chatbot", json={"message": "What is the status of my complaint?"}).json()
    chat_id = amb["conversation_id"]
    assert amb["intent"] == "complaint_status_enquiry"
    assert cid1 in amb["reply"] and cid2 in amb["reply"]
    assert "which complaint" in amb["reply"].lower()
    assert amb["track_complaint_id"] is None

    # Explicit ID query resolves exact complaint, remembers context for follow-up ETA & reopen enquiries
    specific = pax_a.post("/api/chatbot", json={"conversation_id": chat_id, "message": f"Check status of {cid2}"}).json()
    assert specific["intent"] == "complaint_status_enquiry"
    assert specific["track_complaint_id"] == cid2
    assert "electrical" in specific["reply"].lower()

    eta = pax_a.post("/api/chatbot", json={"conversation_id": chat_id, "message": "How long will it take?"}).json()
    assert eta["intent"] == "resolution_time_enquiry"
    assert eta["track_complaint_id"] == cid2
    assert "advisory" in eta["reply"].lower() or "prototype sla" in eta["reply"].lower()

    reopen_q = pax_a.post("/api/chatbot", json={"conversation_id": chat_id, "message": "Can I reopen this complaint?"}).json()
    assert reopen_q["intent"] == "feedback_or_reopen_assistance"
    assert cid2 in reopen_q["reply"]

    # Unauthorized foreign complaint ID retrieval attempt by Passenger B
    unauth = pax_b.post("/api/chatbot", json={"message": f"What is the status of {cid1}?"}).json()
    assert unauth["intent"] == "complaint_status_enquiry"
    assert "could not find complaint" in unauth["reply"].lower()
    assert unauth["track_complaint_id"] is None
    assert "water" not in unauth["reply"].lower()


def test_emergency_unconscious_with_coach_and_no_dispatch_claim(chatbot_env):
    app, _ = chatbot_env
    client = _register_passenger(app, "pax10@example.com")

    res = client.post("/api/chatbot", json={"message": "Someone is unconscious in S4"}).json()
    assert res["intent"] == "emergency_assistance"
    assert res["is_emergency"] is True
    assert res["detected_severity"] == "Critical"
    assert res["collected"]["coach_number"] == "S4"
    assert res["missing_details"] == ["train number"]
    lower = res["reply"].lower()
    assert "139" in lower and "112" in lower
    assert "cannot dispatch" in lower
    assert lower.index("immediately") < lower.index("train")


def test_ai_fallback_and_backend_submission_failure_preserve_draft(chatbot_env, monkeypatch):
    app, testing_session = chatbot_env
    client = _register_passenger(app, "pax11@example.com")

    # Simulate classifier failure -> graceful rule fallback without 500 error
    from app.services import chatbot as chatbot_svc

    monkeypatch.setattr(chatbot_svc, "classify_text", lambda _text: (_ for _ in ()).throw(RuntimeError("model unavailable")))
    res1 = client.post("/api/chatbot", json={"message": "Broken latch in B2"}).json()
    assert res1["detected_category"] == "Other"
    assert res1["collected"]["coach_number"] == "B2"
    cid = res1["conversation_id"]

    res2 = client.post("/api/chatbot", json={"conversation_id": cid, "message": "12951"}).json()
    assert res2["stage"] == "await_confirmation"

    # Simulate backend submission failure during confirm -> draft stays await_confirmation, 0 complaints created
    monkeypatch.setattr(main, "_register_complaint_in_db", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("db write failed")))
    failed_confirm = client.post("/api/chatbot", json={"conversation_id": cid, "action": "confirm"})
    assert failed_confirm.status_code == 503
    assert "temporarily unavailable" in failed_confirm.json()["detail"].lower()

    db = testing_session()
    assert db.query(Complaint).count() == 0
    db.close()
