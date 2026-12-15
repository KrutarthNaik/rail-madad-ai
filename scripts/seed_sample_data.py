"""Seed fictional cross-portal demo data across Passenger, Staff, and Admin views.

Run from the project directory with:
    .venv\\Scripts\\python scripts\\seed_sample_data.py

Safe to run repeatedly: existing user records, passwords, and demo IDs are preserved.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import secrets
import sys
from typing import Any

from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.database import (
    Base,
    SessionLocal,
    engine,
    migrate_ai_prediction_schema,
    migrate_assignment_schema,
    migrate_auth_schema,
    migrate_chatbot_schema,
    migrate_hitl_correction_schema,
    migrate_incident_grouping_schema,
    migrate_journey_schema,
    migrate_maintenance_schema,
    migrate_offline_idempotency_schema,
    migrate_sla_schema,
    migrate_verified_resolution_schema,
)
from app.models import (
    AuditLog,
    ChatbotConversation,
    Complaint,
    ComplaintAICorrection,
    ComplaintAssignmentHistory,
    ComplaintAttachment,
    ComplaintDuplicateSuggestion,
    ComplaintResolutionRecord,
    ComplaintStatusHistory,
    InAppNotification,
    IncidentGroup,
    MaintenanceRecommendationAction,
    PassengerUser,
    SLAPolicy,
    StaffUser,
)
from app.security import hash_password
from app.services.classifier import classify_text
from app.services.estimation import invalidate_estimation_cache
from app.services.routing import route_complaint


SAMPLES = [
    {
        "id": "RM-DEMO-0001", "days_ago": 0, "train": "TEST-12951", "coach": "B2",
        "from": "DEMO-START", "to": "DEMO-END", "status": "Submitted",
        "text": "The washroom in coach B2 is dirty and there is no water from the tap.",
    },
    {
        "id": "RM-DEMO-0002", "days_ago": 0, "train": "TEST-12001", "coach": "A1",
        "from": "DEMO-NORTH", "to": "DEMO-SOUTH", "status": "Under Review",
        "text": "The fan is not working in berth 21 and the coach is very hot.",
    },
    {
        "id": "RM-DEMO-0003", "days_ago": 1, "train": "TEST-12951", "coach": "B2",
        "from": "DEMO-START", "to": "DEMO-END", "status": "Assigned",
        "text": "The washroom tap has no water supply in coach B2.",
    },
    {
        "id": "RM-DEMO-0004", "days_ago": 1, "train": "TEST-12259", "coach": "S4",
        "from": "DEMO-EAST", "to": "DEMO-WEST", "status": "In Progress",
        "text": "The pantry vendor supplied stale food and overcharged for the meal.",
    },
    {
        "id": "RM-DEMO-0005", "days_ago": 2, "train": "TEST-12627", "coach": "C1",
        "from": "DEMO-CITY-A", "to": "DEMO-CITY-B", "status": "Submitted",
        "text": "A passenger's wallet was stolen from the seat area; please help report the theft.",
    },
    {
        "id": "RM-DEMO-0006", "days_ago": 2, "train": "TEST-12627", "coach": "C1",
        "from": "DEMO-CITY-A", "to": "DEMO-CITY-B", "status": "Escalated",
        "text": "A passenger is unconscious and having breathing difficulty. Medical assistance is needed urgently.",
    },
    {
        "id": "RM-DEMO-0007", "days_ago": 3, "train": "TEST-11001", "coach": "D3",
        "from": "DEMO-ALPHA", "to": "DEMO-BETA", "status": "Resolved",
        "text": "The seat is broken and the window is cracked in coach D3.",
    },
    {
        "id": "RM-DEMO-0008", "days_ago": 4, "train": "TEST-11001", "coach": "D3",
        "from": "DEMO-ALPHA", "to": "DEMO-BETA", "status": "Closed",
        "text": "The attendant was rude when asked for help with the berth.",
    },
    {
        "id": "RM-DEMO-0009", "days_ago": 5, "train": "TEST-15000", "coach": "G1",
        "from": "DEMO-ONE", "to": "DEMO-TWO", "status": "Submitted",
        "text": "There is garbage and a bad smell near the doorway of coach G1.",
    },
    {
        "id": "RM-DEMO-0010", "days_ago": 6, "train": "TEST-15000", "coach": "G1",
        "from": "DEMO-ONE", "to": "DEMO-TWO", "status": "Resolved",
        "text": "Suggestion: please add clearer coach direction signs at the demo station.",
    },
]


def ensure_schema() -> None:
    """Create missing tables and apply idempotent column migrations on the active engine."""
    Base.metadata.create_all(bind=engine)
    for migrate_fn in (
        migrate_journey_schema,
        migrate_auth_schema,
        migrate_assignment_schema,
        migrate_ai_prediction_schema,
        migrate_hitl_correction_schema,
        migrate_sla_schema,
        migrate_incident_grouping_schema,
        migrate_verified_resolution_schema,
        migrate_maintenance_schema,
        migrate_offline_idempotency_schema,
        migrate_chatbot_schema,
    ):
        migrate_fn()


def _ensure_demo_png(
    upload_dir: Path,
    rel_filename: str,
    title: str,
    subtitle: str,
    accent_rgb: tuple[int, int, int],
) -> tuple[str, int]:
    """Generate a compact valid PNG demo image inside upload_dir/demo if not already present."""
    demo_dir = upload_dir.resolve() / "demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    target = demo_dir / rel_filename
    if not target.is_file() or target.stat().st_size == 0:
        img = Image.new("RGB", (360, 220), (244, 247, 250))
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 0, 360, 50), fill=(7, 29, 43))
        draw.rectangle((0, 50, 360, 56), fill=accent_rgb)
        draw.rectangle((16, 72, 344, 200), fill=(255, 255, 255), outline=(203, 213, 225), width=2)
        draw.rectangle((28, 86, 36, 186), fill=accent_rgb)
        draw.text((18, 18), "RAIL MADAD AI  |  FICTIONAL DEMO EVIDENCE", fill=(224, 242, 254))
        draw.text((48, 92), title[:44], fill=(15, 23, 42))
        draw.text((48, 118), subtitle[:48], fill=(71, 85, 105))
        draw.text((48, 142), subtitle[48:96], fill=(71, 85, 105))
        draw.text((48, 172), "Synthetic prototype illustration (no personal data)", fill=(100, 116, 139))
        img.save(target, format="PNG")
    return f"demo/{rel_filename}", target.stat().st_size


def _random_password_hash() -> str:
    return hash_password(secrets.token_urlsafe(20))


def seed_legacy_samples(db: Session, *, now: datetime) -> int:
    """Seed original RM-DEMO-0001..0010 records without modifying existing rows."""
    existing_ids = {
        row[0]
        for row in db.query(Complaint.complaint_id).filter(
            Complaint.complaint_id.in_([sample["id"] for sample in SAMPLES])
        ).all()
    }
    added = 0
    for sample in SAMPLES:
        if sample["id"] in existing_ids:
            continue
        classification = classify_text(sample["text"])
        routing = route_complaint(classification.category, classification.department)
        created = now - timedelta(days=sample["days_ago"])
        db.add(Complaint(
            complaint_id=sample["id"],
            passenger_name="Sample Passenger",
            train_number=sample["train"],
            coach_number=sample["coach"],
            journey_from=sample["from"],
            journey_to=sample["to"],
            description=sample["text"],
            media_type="text",
            extracted_metadata=json.dumps({"demo_data": True}),
            category=classification.category,
            subcategory=classification.subcategory,
            severity=classification.severity,
            priority_score=classification.priority_score,
            department=routing["department"],
            ai_predicted_category=classification.category,
            ai_predicted_subcategory=classification.subcategory,
            ai_predicted_severity=classification.severity,
            ai_predicted_department=routing["department"],
            ai_confidence=classification.confidence,
            ai_method="keyword_baseline_demo",
            ai_summary=classification.summary + " Fictional sample record for local testing.",
            status=sample["status"],
            assigned_to="Demo Staff" if sample["status"] in {"Assigned", "In Progress"} else None,
            human_reviewed=sample["status"] in {"Resolved", "Closed"},
            created_at=created,
            updated_at=created,
        ))
        added += 1
    return added


def seed_showcase_data(
    db: Session,
    upload_dir: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Populate interconnected showcase records across Passenger, Staff, and Admin portals."""
    ts = now or datetime.now(timezone.utc)
    today = ts.date()
    summary: dict[str, Any] = {
        "staff_added": 0,
        "passengers_added": 0,
        "showcase_complaints_added": 0,
        "attachments_added": 0,
        "notifications_added": 0,
        "audits_added": 0,
    }

    # 1. Resolve or create Admin, existing Housekeeping Staff, and specialist Staff/Viewer accounts
    admin_user = (
        db.query(StaffUser)
        .filter(StaffUser.role == "admin", StaffUser.enabled.is_(True))
        .order_by(StaffUser.id.asc())
        .first()
    )
    if admin_user is None:
        admin_user = StaffUser(
            username="demo.admin.showcase",
            password_hash=_random_password_hash(),
            role="admin",
            enabled=True,
            available=True,
        )
        db.add(admin_user)
        summary["staff_added"] += 1
        db.flush()

    housekeeping_staff = (
        db.query(StaffUser)
        .filter(
            StaffUser.role == "staff",
            StaffUser.department == "Housekeeping",
            StaffUser.enabled.is_(True),
        )
        .order_by(StaffUser.id.asc())
        .first()
    )
    if housekeeping_staff is None:
        housekeeping_staff = StaffUser(
            username="staff.housekeeping.demo",
            password_hash=_random_password_hash(),
            role="staff",
            department="Housekeeping",
            enabled=True,
            available=True,
        )
        db.add(housekeeping_staff)
        summary["staff_added"] += 1
        db.flush()

    specialist_specs = [
        ("staff.electrical.demo", "staff", "Electrical"),
        ("staff.water.demo", "staff", "Water / Sanitation"),
        ("staff.coach.demo", "staff", "Coach Maintenance"),
        ("staff.medical.demo", "staff", "Medical Assistance"),
        ("viewer.ops.demo", "viewer", None),
    ]
    existing_staff_by_name = {u.username: u for u in db.query(StaffUser).all()}
    for uname, role, dept in specialist_specs:
        if uname not in existing_staff_by_name:
            user = StaffUser(
                username=uname,
                password_hash=_random_password_hash(),
                role=role,
                department=dept,
                enabled=True,
                available=True,
            )
            db.add(user)
            existing_staff_by_name[uname] = user
            summary["staff_added"] += 1
    db.flush()

    # 2. Resolve existing Passenger accounts so active local passenger logins see full data
    existing_pax_by_email = {p.email: p for p in db.query(PassengerUser).all()}

    def _ensure_passenger(email: str) -> PassengerUser:
        if email in existing_pax_by_email:
            return existing_pax_by_email[email]
        pax = PassengerUser(
            email=email,
            password_hash=_random_password_hash(),
            enabled=True,
        )
        db.add(pax)
        db.flush()
        existing_pax_by_email[email] = pax
        summary["passengers_added"] += 1
        return pax

    co_pax = _ensure_passenger("co.traveller.demo@rail-madad.test")
    krutarth_pax = existing_pax_by_email.get("krutarthn12@gmail.com")
    sample_pax = existing_pax_by_email.get("sample.passenger.20261205@rail-madad.test")
    if krutarth_pax is None and sample_pax is None:
        sample_pax = _ensure_passenger("sample.passenger.showcase@rail-madad.test")

    primary_pax = krutarth_pax or sample_pax
    assert primary_pax is not None
    secondary_pax = (
        sample_pax
        if (sample_pax is not None and sample_pax.id != primary_pax.id)
        else co_pax
    )

    # 3. Ensure default SLA Policies exist
    existing_sla = {row.severity for row in db.query(SLAPolicy).all()}
    for sev, mins in (("Critical", 15), ("High", 60), ("Medium", 240), ("Low", 1440)):
        if sev not in existing_sla:
            db.add(SLAPolicy(severity=sev, deadline_minutes=mins, updated_by=admin_user.username))
    db.flush()

    # 4. Ensure confirmed IncidentGroup INC-SHOW-202601 exists
    inc_group = (
        db.query(IncidentGroup)
        .filter(IncidentGroup.incident_id == "INC-SHOW-202601")
        .first()
    )
    if inc_group is None:
        inc_group = IncidentGroup(
            incident_id="INC-SHOW-202601",
            primary_complaint_id="RM-SHOW-0103",
            train_number_norm="12951",
            coach_number_norm="B2",
            journey_date=today,
            category="Water Supply",
            subcategory="No water in tap",
            department="Water / Sanitation",
            title="Train 12951 Coach B2 water supply outage",
            status="In Progress",
            created_by=admin_user.username,
            created_at=ts - timedelta(minutes=34),
            updated_at=ts - timedelta(minutes=15),
        )
        db.add(inc_group)
        db.flush()

    # 5. Prepare synthetic before/after demo PNG assets in uploads/demo/
    png_0101 = _ensure_demo_png(
        upload_dir,
        "rm_show_0101_issue.png",
        "Coach B3 Washroom Inspection Needed",
        "Wet floor and depleted soap dispenser reported near berth 24.",
        (3, 105, 161),
    )
    png_0107_before = _ensure_demo_png(
        upload_dir,
        "rm_show_0107_before.png",
        "BEFORE: Coach B2 Vestibule Aisle Litter",
        "Passenger-submitted photo before onboard housekeeping service.",
        (180, 83, 9),
    )
    png_0107_after = _ensure_demo_png(
        upload_dir,
        "rm_show_0107_after.png",
        "AFTER: Coach B2 Swept & Wet-Mopped",
        "Staff resolution photo showing clean aisle and fresh waste liner.",
        (4, 120, 87),
    )
    png_0112_before = _ensure_demo_png(
        upload_dir,
        "rm_show_0112_before.png",
        "BEFORE: Coach B4 Bay Spill",
        "Beverage spill reported along middle aisle bay.",
        (180, 83, 9),
    )
    png_0112_after = _ensure_demo_png(
        upload_dir,
        "rm_show_0112_after.png",
        "AFTER: Coach B4 Bay Sanitized",
        "Completed floor mopping verified by onboard supervisor.",
        (4, 120, 87),
    )

    # 6. Define comprehensive cross-portal showcase complaints
    hk_user = housekeeping_staff.username
    showcase_specs: list[dict[str, Any]] = [
        {
            "complaint_id": "RM-SHOW-0101",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B3",
            "seat_number": "24",
            "journey_date": today,
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Washroom near berth 24 in coach B3 has wet floor, blocked sink drain, and empty liquid soap.",
            "media_type": "image",
            "category": "Cleanliness",
            "subcategory": "Dirty toilet",
            "severity": "High",
            "priority_score": 78,
            "department": "Housekeeping",
            "ai_confidence": 0.88,
            "manual_review_required": False,
            "status": "In Progress",
            "assigned_to": hk_user,
            "created_at": ts - timedelta(minutes=26),
            "updated_at": ts - timedelta(minutes=9),
            "sla_deadline": ts + timedelta(minutes=34),
            "attachments": [
                ("coach_b3_washroom_before.png", png_0101, "complaint", None, None),
            ],
            "history": [
                (None, "Submitted", primary_pax.email, "Complaint submitted with photo evidence", ts - timedelta(minutes=26)),
                ("Submitted", "Assigned", "system", f"Auto-routed to Housekeeping ({hk_user})", ts - timedelta(minutes=22)),
                ("Assigned", "In Progress", hk_user, "Onboard housekeeping attendant dispatched with cleaning kit", ts - timedelta(minutes=9)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0102",
            "pax": secondary_pax,
            "pax_name": "Demo Passenger (Co-passenger)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B3",
            "seat_number": "28",
            "journey_date": today,
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Toilet floor in coach B3 is dirty, sink drain clogged and soap dispenser empty.",
            "media_type": "text",
            "category": "Cleanliness",
            "subcategory": "Dirty toilet",
            "severity": "Medium",
            "priority_score": 60,
            "department": "Housekeeping",
            "ai_confidence": 0.84,
            "manual_review_required": False,
            "status": "Assigned",
            "assigned_to": hk_user,
            "created_at": ts - timedelta(minutes=19),
            "updated_at": ts - timedelta(minutes=16),
            "sla_deadline": ts + timedelta(minutes=221),
            "history": [
                (None, "Submitted", secondary_pax.email, "Complaint submitted", ts - timedelta(minutes=19)),
                ("Submitted", "Assigned", "system", f"Assigned to Housekeeping ({hk_user})", ts - timedelta(minutes=16)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0103",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B2",
            "seat_number": "14",
            "journey_date": today,
            "journey_from": "Vadodara Jn",
            "journey_to": "New Delhi",
            "description": "No water supply coming from either washroom tap or outside handwash basin in coach B2.",
            "media_type": "text",
            "category": "Water Supply",
            "subcategory": "No water in tap",
            "severity": "High",
            "priority_score": 82,
            "department": "Water / Sanitation",
            "ai_confidence": 0.91,
            "manual_review_required": False,
            "status": "In Progress",
            "assigned_to": "staff.water.demo",
            "incident_group_id": inc_group.id,
            "created_at": ts - timedelta(minutes=36),
            "updated_at": ts - timedelta(minutes=14),
            "sla_deadline": ts + timedelta(minutes=24),
            "history": [
                (None, "Submitted", primary_pax.email, "Complaint logged", ts - timedelta(minutes=36)),
                ("Submitted", "Assigned", admin_user.username, "Assigned to Water / Sanitation (staff.water.demo)", ts - timedelta(minutes=30)),
                ("Assigned", "In Progress", "staff.water.demo", "Coordinating overhead tank watering at Kota Jn", ts - timedelta(minutes=14)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0104",
            "pax": co_pax,
            "pax_name": "Demo Co-Traveller",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B2",
            "seat_number": "22",
            "journey_date": today,
            "journey_from": "Surat",
            "journey_to": "New Delhi",
            "description": "Water taps in coach B2 washrooms are completely dry since the last station.",
            "media_type": "text",
            "category": "Water Supply",
            "subcategory": "No water in tap",
            "severity": "High",
            "priority_score": 80,
            "department": "Water / Sanitation",
            "ai_confidence": 0.89,
            "manual_review_required": False,
            "status": "In Progress",
            "assigned_to": "staff.water.demo",
            "incident_group_id": inc_group.id,
            "created_at": ts - timedelta(minutes=31),
            "updated_at": ts - timedelta(minutes=14),
            "sla_deadline": ts + timedelta(minutes=29),
            "history": [
                (None, "Submitted", co_pax.email, "Complaint logged", ts - timedelta(minutes=31)),
                ("Submitted", "In Progress", admin_user.username, "Grouped into shared incident INC-SHOW-202601", ts - timedelta(minutes=14)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0105",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12301",
            "train_name": "Howrah Rajdhani Express",
            "coach_number": "A1",
            "seat_number": "11",
            "journey_date": today,
            "journey_from": "Howrah Jn",
            "journey_to": "New Delhi",
            "description": "Wall unit beside berth 11 is dead and my laptop plug will not power on.",
            "ocr_text": "110V LAPTOP / MOBILE SOCKET ONLY - ISOLATED",
            "media_type": "text",
            "category": "Electrical",
            "subcategory": "Charging point not working",
            "severity": "Medium",
            "priority_score": 64,
            "department": "Electrical",
            "ai_predicted_category": "Other",
            "ai_predicted_subcategory": "General",
            "ai_predicted_severity": "Low",
            "ai_predicted_department": "General Helpdesk",
            "ai_confidence": 0.52,
            "ai_evidence_sources": json.dumps(["text", "ocr"]),
            "manual_review_required": True,
            "human_reviewed": True,
            "ai_corrected": True,
            "corrected_by": admin_user.username,
            "corrected_at": ts - timedelta(minutes=35),
            "correction_reason": "OCR text and berth description confirm faulty 110V charging socket in coach A1.",
            "status": "In Progress",
            "assigned_to": "staff.electrical.demo",
            "created_at": ts - timedelta(minutes=52),
            "updated_at": ts - timedelta(minutes=20),
            "sla_deadline": ts + timedelta(minutes=188),
            "history": [
                (None, "Submitted", primary_pax.email, "Complaint logged", ts - timedelta(minutes=52)),
                ("Submitted", "Assigned", admin_user.username, "AI classification corrected to Electrical; assigned to staff.electrical.demo", ts - timedelta(minutes=35)),
                ("Assigned", "In Progress", "staff.electrical.demo", "Checking distribution fuse for bay 9-12 sockets", ts - timedelta(minutes=20)),
            ],
            "ai_correction_record": {
                "original_category": "Other",
                "original_subcategory": "General",
                "original_severity": "Low",
                "original_department": "General Helpdesk",
                "corrected_category": "Electrical",
                "corrected_subcategory": "Charging point not working",
                "corrected_severity": "Medium",
                "corrected_department": "Electrical",
                "reason": "OCR text and berth description confirm faulty 110V charging socket in coach A1.",
                "reviewer_username": admin_user.username,
                "reviewer_role": "admin",
                "created_at": ts - timedelta(minutes=35),
            },
        },
        {
            "complaint_id": "RM-SHOW-0106",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B2",
            "seat_number": "06",
            "journey_date": today,
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Bio-toilet in coach B2 is overflowing into the corridor near door and creating a slip hazard.",
            "media_type": "text",
            "category": "Cleanliness",
            "subcategory": "Dirty toilet",
            "severity": "Critical",
            "priority_score": 95,
            "department": "Housekeeping",
            "ai_confidence": 0.93,
            "manual_review_required": False,
            "status": "Escalated",
            "assigned_to": hk_user,
            "created_at": ts - timedelta(minutes=29),
            "updated_at": ts - timedelta(minutes=6),
            "sla_deadline": ts - timedelta(minutes=14),
            "sla_escalated_at": ts - timedelta(minutes=6),
            "sla_escalation_reason": "Critical 15m SLA deadline expired; auto-escalated to Housekeeping supervisor & admin.",
            "history": [
                (None, "Submitted", primary_pax.email, "Urgent sanitation hazard logged", ts - timedelta(minutes=29)),
                ("Submitted", "Assigned", "system", f"Assigned to {hk_user}", ts - timedelta(minutes=28)),
                ("Assigned", "Escalated", "sla_monitor", "Critical SLA target breached; escalated for immediate station response", ts - timedelta(minutes=6)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0107",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B2",
            "seat_number": "19",
            "journey_date": today,
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Food wrappers and overflowing dustbin in coach B2 vestibule aisle need cleaning.",
            "media_type": "image",
            "category": "Cleanliness",
            "subcategory": "Garbage",
            "severity": "Medium",
            "priority_score": 62,
            "department": "Housekeeping",
            "ai_confidence": 0.87,
            "manual_review_required": False,
            "human_reviewed": True,
            "status": "Resolved",
            "assigned_to": hk_user,
            "resolved_by": hk_user,
            "resolved_at": ts - timedelta(minutes=18),
            "resolution_note": "Vestibule and berth aisle swept, wet-mopped with disinfectant, and fresh waste liner fitted.",
            "resolution_cycle": 1,
            "passenger_confirmation_status": "pending",
            "created_at": ts - timedelta(minutes=64),
            "updated_at": ts - timedelta(minutes=18),
            "sla_deadline": ts + timedelta(minutes=176),
            "attachments": [
                ("coach_b2_vestibule_before.png", png_0107_before, "complaint", None, None),
                ("coach_b2_vestibule_after.png", png_0107_after, "resolution", hk_user, 1),
            ],
            "resolution_record": {
                "cycle": 1,
                "resolved_by": hk_user,
                "resolution_note": "Vestibule and berth aisle swept, wet-mopped with disinfectant, and fresh waste liner fitted.",
                "resolved_at": ts - timedelta(minutes=18),
                "confirmation_status": "pending",
            },
            "history": [
                (None, "Submitted", primary_pax.email, "Submitted with before photo", ts - timedelta(minutes=64)),
                ("Submitted", "In Progress", hk_user, "Attendant clearing vestibule bin and floor", ts - timedelta(minutes=40)),
                ("In Progress", "Resolved", hk_user, "Cleaned and uploaded resolution photo; awaiting passenger confirmation", ts - timedelta(minutes=18)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0108",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B2",
            "seat_number": "31",
            "journey_date": today - timedelta(days=1),
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Strong foul odour near washroom corridor in coach B2 returning within minutes.",
            "media_type": "text",
            "category": "Cleanliness",
            "subcategory": "Foul smell",
            "severity": "High",
            "priority_score": 76,
            "department": "Housekeeping",
            "ai_confidence": 0.85,
            "manual_review_required": False,
            "status": "Under Review",
            "assigned_to": hk_user,
            "resolution_cycle": 1,
            "reopen_count": 1,
            "passenger_confirmation_status": "rejected",
            "passenger_confirmed_at": ts - timedelta(minutes=12),
            "passenger_rejection_reason": "Odour persisted near washroom corridor after initial air spray; drain trap needs deep cleaning.",
            "created_at": ts - timedelta(days=1, hours=2),
            "updated_at": ts - timedelta(minutes=12),
            "sla_deadline": ts + timedelta(minutes=48),
            "resolution_record": {
                "cycle": 1,
                "resolved_by": hk_user,
                "resolution_note": "Applied deodorizer spray in corridor.",
                "resolved_at": ts - timedelta(minutes=30),
                "confirmation_status": "rejected",
                "confirmed_by": primary_pax.email,
                "confirmed_at": ts - timedelta(minutes=12),
                "rejection_reason": "Odour persisted near washroom corridor after initial air spray; drain trap needs deep cleaning.",
            },
            "history": [
                (None, "Submitted", primary_pax.email, "Complaint logged", ts - timedelta(days=1, hours=2)),
                ("Submitted", "In Progress", hk_user, "Housekeeping checking corridor", ts - timedelta(minutes=50)),
                ("In Progress", "Resolved", hk_user, "Applied deodorizer spray in corridor.", ts - timedelta(minutes=30)),
                ("Resolved", "Under Review", primary_pax.email, "Passenger rejected resolution and reopened complaint", ts - timedelta(minutes=12)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0109",
            "pax": secondary_pax,
            "pax_name": "Demo Passenger",
            "train_number": "12259",
            "train_name": "Sealdah Duronto Express",
            "coach_number": "B1",
            "seat_number": "41",
            "journey_date": today,
            "journey_from": "Sealdah",
            "journey_to": "New Delhi",
            "description": "Evening tea tray had cold snack packet and no printed bill was given by vendor.",
            "media_type": "text",
            "category": "Catering",
            "subcategory": "Food quality / overcharging",
            "severity": "Medium",
            "priority_score": 56,
            "department": "Catering",
            "ai_confidence": 0.49,
            "manual_review_required": True,
            "human_reviewed": False,
            "status": "Submitted",
            "assigned_to": None,
            "created_at": ts - timedelta(minutes=24),
            "updated_at": ts - timedelta(minutes=24),
            "sla_deadline": ts + timedelta(minutes=216),
            "history": [
                (None, "Submitted", secondary_pax.email, "Awaiting department staff assignment & AI review", ts - timedelta(minutes=24)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0110",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12301",
            "train_name": "Howrah Rajdhani Express",
            "coach_number": "A1",
            "seat_number": "18",
            "journey_date": today - timedelta(days=2),
            "journey_from": "Howrah Jn",
            "journey_to": "New Delhi",
            "description": "AC airflow in coach A1 coupe C is warm and cabin temperature feels humid.",
            "media_type": "text",
            "category": "Electrical",
            "subcategory": "AC not cooling",
            "severity": "High",
            "priority_score": 79,
            "department": "Electrical",
            "ai_confidence": 0.58,
            "manual_review_required": True,
            "human_reviewed": False,
            "status": "In Progress",
            "assigned_to": "staff.electrical.demo",
            "created_at": ts - timedelta(days=2, hours=1),
            "updated_at": ts - timedelta(minutes=42),
            "sla_deadline": ts + timedelta(minutes=35),
            "history": [
                (None, "Submitted", primary_pax.email, "AC cooling complaint submitted", ts - timedelta(days=2, hours=1)),
                ("Submitted", "In Progress", "staff.electrical.demo", "Monitoring roof HVAC thermostat relay", ts - timedelta(minutes=42)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0111",
            "pax": secondary_pax,
            "pax_name": "Demo Passenger",
            "train_number": "12301",
            "train_name": "Howrah Rajdhani Express",
            "coach_number": "A2",
            "seat_number": "08",
            "journey_date": today,
            "journey_from": "Dhanbad Jn",
            "journey_to": "New Delhi",
            "description": "Senior citizen passenger experiencing acute dizziness and high blood pressure in coach A2; medical doctor needed at next halt.",
            "media_type": "text",
            "category": "Medical Assistance",
            "subcategory": "Medical emergency",
            "severity": "Critical",
            "priority_score": 98,
            "department": "Medical Assistance",
            "ai_confidence": 0.96,
            "manual_review_required": False,
            "status": "Escalated",
            "assigned_to": "staff.medical.demo",
            "created_at": ts - timedelta(minutes=21),
            "updated_at": ts - timedelta(minutes=3),
            "sla_deadline": ts - timedelta(minutes=6),
            "sla_escalated_at": ts - timedelta(minutes=3),
            "sla_escalation_reason": "Critical medical alert coordinated with upcoming station medical team.",
            "history": [
                (None, "Submitted", secondary_pax.email, "Emergency medical request logged", ts - timedelta(minutes=21)),
                ("Submitted", "Escalated", "staff.medical.demo", "Station railway doctor alerted for next halt arrival", ts - timedelta(minutes=3)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0112",
            "pax": secondary_pax,
            "pax_name": "Demo Passenger",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B4",
            "seat_number": "15",
            "journey_date": today,
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Spilled beverage along middle bay floor in coach B4 needs mopping.",
            "media_type": "image",
            "category": "Cleanliness",
            "subcategory": "Cabin cleaning",
            "severity": "Medium",
            "priority_score": 58,
            "department": "Housekeeping",
            "ai_confidence": 0.86,
            "manual_review_required": False,
            "human_reviewed": True,
            "status": "Resolved",
            "assigned_to": hk_user,
            "resolved_by": hk_user,
            "resolved_at": ts - timedelta(minutes=25),
            "resolution_note": "Coach B4 bay floor mopped dry and sanitized by onboard attendant.",
            "resolution_cycle": 1,
            "passenger_confirmation_status": "pending",
            "created_at": ts - timedelta(minutes=70),
            "updated_at": ts - timedelta(minutes=25),
            "sla_deadline": ts + timedelta(minutes=170),
            "attachments": [
                ("coach_b4_spill_before.png", png_0112_before, "complaint", None, None),
                ("coach_b4_clean_after.png", png_0112_after, "resolution", hk_user, 1),
            ],
            "resolution_record": {
                "cycle": 1,
                "resolved_by": hk_user,
                "resolution_note": "Coach B4 bay floor mopped dry and sanitized by onboard attendant.",
                "resolved_at": ts - timedelta(minutes=25),
                "confirmation_status": "pending",
            },
            "history": [
                (None, "Submitted", secondary_pax.email, "Submitted with spill photo", ts - timedelta(minutes=70)),
                ("Submitted", "Resolved", hk_user, "Floor mopped and after-photo attached", ts - timedelta(minutes=25)),
            ],
        },
        # Historical completed cohort (>= 3 valid samples for Cleanliness / Housekeeping / Medium ETA + sentiment)
        {
            "complaint_id": "RM-SHOW-0201",
            "pax": primary_pax,
            "pax_name": "Demo Passenger (Primary)",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B5",
            "seat_number": "12",
            "journey_date": today - timedelta(days=2),
            "journey_from": "Mumbai Central",
            "journey_to": "New Delhi",
            "description": "Washroom mirror and basin in coach B5 required cleaning.",
            "media_type": "text",
            "category": "Cleanliness",
            "subcategory": "Dirty toilet",
            "severity": "Medium",
            "priority_score": 58,
            "department": "Housekeeping",
            "ai_confidence": 0.88,
            "manual_review_required": False,
            "human_reviewed": True,
            "status": "Closed",
            "assigned_to": hk_user,
            "resolved_by": hk_user,
            "resolved_at": ts - timedelta(days=2, hours=3, minutes=26),
            "resolution_note": "Sanitized washroom basin and replenished soap dispenser.",
            "resolution_cycle": 1,
            "passenger_confirmation_status": "accepted",
            "passenger_confirmed_at": ts - timedelta(days=2, hours=3, minutes=10),
            "passenger_feedback": "Quick response by onboard housekeeping team, thank you!",
            "feedback_sentiment": "Positive",
            "created_at": ts - timedelta(days=2, hours=4),
            "updated_at": ts - timedelta(days=2, hours=3, minutes=10),
            "history": [
                (None, "Submitted", primary_pax.email, "Complaint submitted", ts - timedelta(days=2, hours=4)),
                ("Submitted", "Resolved", hk_user, "Sanitized washroom basin", ts - timedelta(days=2, hours=3, minutes=26)),
                ("Resolved", "Closed", primary_pax.email, "Passenger confirmed resolution", ts - timedelta(days=2, hours=3, minutes=10)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0202",
            "pax": secondary_pax,
            "pax_name": "Demo Passenger",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B1",
            "seat_number": "07",
            "journey_date": today - timedelta(days=4),
            "journey_from": "Kota Jn",
            "journey_to": "New Delhi",
            "description": "Side lower berth floor in coach B1 needed sweeping after boarding.",
            "media_type": "text",
            "category": "Cleanliness",
            "subcategory": "Cabin cleaning",
            "severity": "Medium",
            "priority_score": 55,
            "department": "Housekeeping",
            "ai_confidence": 0.85,
            "manual_review_required": False,
            "human_reviewed": True,
            "status": "Closed",
            "assigned_to": hk_user,
            "resolved_by": hk_user,
            "resolved_at": ts - timedelta(days=4, hours=4, minutes=14),
            "resolution_note": "Swept and mopped bay floor.",
            "resolution_cycle": 1,
            "passenger_confirmation_status": "accepted",
            "passenger_confirmed_at": ts - timedelta(days=4, hours=4),
            "passenger_feedback": "Clean and prompt service.",
            "feedback_sentiment": "Positive",
            "created_at": ts - timedelta(days=4, hours=5),
            "updated_at": ts - timedelta(days=4, hours=4),
            "history": [
                (None, "Submitted", secondary_pax.email, "Complaint submitted", ts - timedelta(days=4, hours=5)),
                ("Submitted", "Resolved", hk_user, "Swept and mopped bay floor", ts - timedelta(days=4, hours=4, minutes=14)),
                ("Resolved", "Closed", secondary_pax.email, "Passenger confirmed resolution", ts - timedelta(days=4, hours=4)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0203",
            "pax": co_pax,
            "pax_name": "Demo Co-Traveller",
            "train_number": "12002",
            "train_name": "Bhopal Shatabdi Express",
            "coach_number": "C2",
            "seat_number": "33",
            "journey_date": today - timedelta(days=6),
            "journey_from": "New Delhi",
            "journey_to": "Agra Cantt",
            "description": "Tray table and aisle carpet in chair car C2 needed cleaning.",
            "media_type": "text",
            "category": "Cleanliness",
            "subcategory": "Cabin cleaning",
            "severity": "Medium",
            "priority_score": 54,
            "department": "Housekeeping",
            "ai_confidence": 0.83,
            "manual_review_required": False,
            "human_reviewed": True,
            "status": "Closed",
            "assigned_to": hk_user,
            "resolved_by": hk_user,
            "resolved_at": ts - timedelta(days=6, hours=2, minutes=6),
            "resolution_note": "Wiped tray table and vacuumed aisle section.",
            "resolution_cycle": 1,
            "passenger_confirmation_status": "accepted",
            "passenger_confirmed_at": ts - timedelta(days=6, hours=1, minutes=50),
            "passenger_feedback": "Handled adequately before arrival.",
            "feedback_sentiment": "Neutral",
            "created_at": ts - timedelta(days=6, hours=3),
            "updated_at": ts - timedelta(days=6, hours=1, minutes=50),
            "history": [
                (None, "Submitted", co_pax.email, "Complaint submitted", ts - timedelta(days=6, hours=3)),
                ("Submitted", "Resolved", hk_user, "Cleaned tray table", ts - timedelta(days=6, hours=2, minutes=6)),
                ("Resolved", "Closed", co_pax.email, "Passenger confirmed resolution", ts - timedelta(days=6, hours=1, minutes=50)),
            ],
        },
        {
            "complaint_id": "RM-SHOW-0204",
            "pax": secondary_pax,
            "pax_name": "Demo Passenger",
            "train_number": "12951",
            "train_name": "Mumbai Rajdhani Express",
            "coach_number": "B2",
            "seat_number": "09",
            "journey_date": today - timedelta(days=3),
            "journey_from": "Ratlam Jn",
            "journey_to": "New Delhi",
            "description": "Low water flow in western washroom tap of coach B2.",
            "media_type": "text",
            "category": "Water Supply",
            "subcategory": "No water in tap",
            "severity": "Medium",
            "priority_score": 61,
            "department": "Water / Sanitation",
            "ai_confidence": 0.87,
            "manual_review_required": False,
            "human_reviewed": True,
            "status": "Closed",
            "assigned_to": "staff.water.demo",
            "resolved_by": "staff.water.demo",
            "resolved_at": ts - timedelta(days=3, hours=3, minutes=8),
            "resolution_note": "Overhead tank isolation valve opened and pressure verified at Kota Jn.",
            "resolution_cycle": 1,
            "passenger_confirmation_status": "accepted",
            "passenger_confirmed_at": ts - timedelta(days=3, hours=2, minutes=45),
            "passenger_feedback": "Water pressure restored after station halt.",
            "feedback_sentiment": "Positive",
            "created_at": ts - timedelta(days=3, hours=4),
            "updated_at": ts - timedelta(days=3, hours=2, minutes=45),
            "history": [
                (None, "Submitted", secondary_pax.email, "Complaint submitted", ts - timedelta(days=3, hours=4)),
                ("Submitted", "Resolved", "staff.water.demo", "Reset water tank valve", ts - timedelta(days=3, hours=3, minutes=8)),
                ("Resolved", "Closed", secondary_pax.email, "Passenger confirmed closure", ts - timedelta(days=3, hours=2, minutes=45)),
            ],
        },
    ]

    existing_showcase = {
        c.complaint_id: c
        for c in db.query(Complaint)
        .filter(Complaint.complaint_id.in_([spec["complaint_id"] for spec in showcase_specs]))
        .all()
    }

    for spec in showcase_specs:
        cid = spec["complaint_id"]
        if cid in existing_showcase:
            continue
        pax_obj: PassengerUser = spec["pax"]
        pred_cat = spec.get("ai_predicted_category", spec["category"])
        pred_sub = spec.get("ai_predicted_subcategory", spec["subcategory"])
        pred_sev = spec.get("ai_predicted_severity", spec["severity"])
        pred_dept = spec.get("ai_predicted_department", spec["department"])
        attachments_spec = spec.get("attachments", [])
        first_media_name = attachments_spec[0][0] if attachments_spec else None
        first_media_path = attachments_spec[0][1][0] if attachments_spec else None

        complaint = Complaint(
            complaint_id=cid,
            passenger_user_id=pax_obj.id,
            passenger_name=spec["pax_name"],
            train_number=spec["train_number"],
            train_name=spec["train_name"],
            coach_number=spec["coach_number"],
            seat_number=spec.get("seat_number"),
            journey_date=spec.get("journey_date"),
            journey_from=spec.get("journey_from"),
            journey_to=spec.get("journey_to"),
            description=spec["description"],
            ocr_text=spec.get("ocr_text"),
            media_type=spec["media_type"],
            media_filename=first_media_name,
            media_path=first_media_path,
            extracted_metadata=json.dumps({"demo_data": True, "showcase_portal_seed": True}),
            category=spec["category"],
            subcategory=spec["subcategory"],
            severity=spec["severity"],
            priority_score=spec["priority_score"],
            department=spec["department"],
            ai_predicted_category=pred_cat,
            ai_predicted_subcategory=pred_sub,
            ai_predicted_severity=pred_sev,
            ai_predicted_department=pred_dept,
            ai_confidence=spec["ai_confidence"],
            ai_evidence_sources=spec.get("ai_evidence_sources", json.dumps(["text"] if spec["media_type"] == "text" else ["text", "image"])),
            ai_confidence_info=json.dumps({
                "mode": "heuristic_baseline_demo",
                "score": spec["ai_confidence"],
                "note": "Illustrative prototype baseline score, not measured model accuracy.",
            }),
            manual_review_required=spec["manual_review_required"],
            ai_method="keyword_baseline_demo",
            ai_summary=f"{spec['category']} ({spec['subcategory']}) on Train {spec['train_number']} Coach {spec['coach_number']}. Fictional showcase record.",
            status=spec["status"],
            assigned_to=spec.get("assigned_to"),
            human_reviewed=spec.get("human_reviewed", False),
            ai_corrected=spec.get("ai_corrected", False),
            corrected_by=spec.get("corrected_by"),
            corrected_at=spec.get("corrected_at"),
            correction_reason=spec.get("correction_reason"),
            sla_deadline=spec.get("sla_deadline"),
            sla_escalated_at=spec.get("sla_escalated_at"),
            sla_escalation_reason=spec.get("sla_escalation_reason"),
            incident_group_id=spec.get("incident_group_id"),
            resolution_note=spec.get("resolution_note"),
            resolved_by=spec.get("resolved_by"),
            resolved_at=spec.get("resolved_at"),
            resolution_cycle=spec.get("resolution_cycle", 0),
            passenger_confirmation_status=spec.get("passenger_confirmation_status"),
            passenger_confirmed_at=spec.get("passenger_confirmed_at"),
            passenger_rejection_reason=spec.get("passenger_rejection_reason"),
            reopen_count=spec.get("reopen_count", 0),
            passenger_feedback=spec.get("passenger_feedback"),
            feedback_sentiment=spec.get("feedback_sentiment"),
            created_at=spec["created_at"],
            updated_at=spec["updated_at"],
        )
        db.add(complaint)
        db.flush()
        existing_showcase[cid] = complaint
        summary["showcase_complaints_added"] += 1

        if complaint.assigned_to:
            db.add(ComplaintAssignmentHistory(
                complaint_pk=complaint.id,
                from_username=None,
                to_username=complaint.assigned_to,
                department=complaint.department,
                actor_username=admin_user.username,
                action="assigned",
                created_at=spec["created_at"] + timedelta(minutes=2),
            ))

        for fname, (rel_path, size_bytes), kind, uploader, cycle in attachments_spec:
            db.add(ComplaintAttachment(
                complaint_pk=complaint.id,
                filename=fname,
                media_type="image",
                content_type="image/png",
                size_bytes=size_bytes,
                storage_path=rel_path,
                attachment_kind=kind,
                uploaded_by=uploader,
                resolution_cycle=cycle,
                created_at=spec["resolved_at"] if kind == "resolution" and spec.get("resolved_at") else spec["created_at"],
            ))
            summary["attachments_added"] += 1

        for from_st, to_st, actor, note, h_ts in spec.get("history", []):
            db.add(ComplaintStatusHistory(
                complaint_pk=complaint.id,
                from_status=from_st,
                to_status=to_st,
                actor_username=actor,
                note=note,
                created_at=h_ts,
            ))

        res_rec = spec.get("resolution_record")
        if res_rec:
            db.add(ComplaintResolutionRecord(
                complaint_pk=complaint.id,
                cycle=res_rec["cycle"],
                resolved_by=res_rec["resolved_by"],
                resolution_note=res_rec["resolution_note"],
                resolved_at=res_rec["resolved_at"],
                confirmation_status=res_rec["confirmation_status"],
                confirmed_by=res_rec.get("confirmed_by"),
                confirmed_at=res_rec.get("confirmed_at"),
                rejection_reason=res_rec.get("rejection_reason"),
            ))

        corr = spec.get("ai_correction_record")
        if corr:
            db.add(ComplaintAICorrection(
                complaint_pk=complaint.id,
                original_category=corr["original_category"],
                original_subcategory=corr["original_subcategory"],
                original_severity=corr["original_severity"],
                original_department=corr["original_department"],
                previous_category=corr["original_category"],
                previous_subcategory=corr["original_subcategory"],
                previous_severity=corr["original_severity"],
                previous_department=corr["original_department"],
                corrected_category=corr["corrected_category"],
                corrected_subcategory=corr["corrected_subcategory"],
                corrected_severity=corr["corrected_severity"],
                corrected_department=corr["corrected_department"],
                reason=corr["reason"],
                reviewer_username=corr["reviewer_username"],
                reviewer_role=corr["reviewer_role"],
                created_at=corr["created_at"],
            ))

    db.flush()

    # 7. Duplicate Suggestions (1 pending for Staff/Admin review + 1 confirmed for INC-SHOW-202601)
    c0101 = existing_showcase["RM-SHOW-0101"]
    c0102 = existing_showcase["RM-SHOW-0102"]
    c0103 = existing_showcase["RM-SHOW-0103"]
    c0104 = existing_showcase["RM-SHOW-0104"]

    if not db.query(ComplaintDuplicateSuggestion).filter(
        ComplaintDuplicateSuggestion.complaint_pk == c0102.id,
        ComplaintDuplicateSuggestion.candidate_complaint_pk == c0101.id,
    ).first():
        db.add(ComplaintDuplicateSuggestion(
            complaint_pk=c0102.id,
            candidate_complaint_pk=c0101.id,
            similarity_score=0.86,
            text_similarity=0.81,
            match_reasons=json.dumps([
                "Same train 12951 and coach B3",
                "Matching category Cleanliness (Dirty toilet)",
                "High text similarity (0.81)",
            ]),
            status="pending",
            created_at=ts - timedelta(minutes=18),
        ))

    if not db.query(ComplaintDuplicateSuggestion).filter(
        ComplaintDuplicateSuggestion.complaint_pk == c0104.id,
        ComplaintDuplicateSuggestion.candidate_complaint_pk == c0103.id,
    ).first():
        db.add(ComplaintDuplicateSuggestion(
            complaint_pk=c0104.id,
            candidate_complaint_pk=c0103.id,
            similarity_score=0.91,
            text_similarity=0.88,
            match_reasons=json.dumps([
                "Same train 12951 and coach B2",
                "Matching category Water Supply (No water in tap)",
                "High text similarity (0.88)",
            ]),
            status="confirmed",
            reviewed_by=admin_user.username,
            reviewed_at=ts - timedelta(minutes=14),
            created_at=ts - timedelta(minutes=30),
        ))

    # 8. Proactive Maintenance Action (acknowledge 12301:A1:Electrical; keep 12951:B2 alerts open)
    if not db.query(MaintenanceRecommendationAction).filter(
        MaintenanceRecommendationAction.recommendation_key == "12301:A1:Electrical"
    ).first():
        db.add(MaintenanceRecommendationAction(
            recommendation_key="12301:A1:Electrical",
            train_number="12301",
            coach_number="A1",
            category="Electrical",
            status="acknowledged",
            reason="Scheduled roof HVAC relay and berth 110V socket inspection at New Delhi coaching yard.",
            acted_by=admin_user.username,
            acted_at=ts - timedelta(minutes=25),
            incident_count_at_action=2,
        ))

    # 9. In-App Notifications across Passenger, Staff, and Admin
    notif_specs = [
        (
            "passenger", primary_pax.id, None, existing_showcase["RM-SHOW-0107"],
            "resolved", "Resolution ready to confirm",
            "RM-SHOW-0107 (Coach B2 vestibule cleaning) has been resolved with photo proof. Please confirm or reopen.",
            False, ts - timedelta(minutes=18),
        ),
        (
            "passenger", primary_pax.id, None, existing_showcase["RM-SHOW-0101"],
            "status_updated", "Housekeeping attendant in progress",
            f"RM-SHOW-0101 (Coach B3 washroom) is now In Progress with {hk_user}.",
            False, ts - timedelta(minutes=9),
        ),
        (
            "passenger", secondary_pax.id, None, existing_showcase["RM-SHOW-0112"],
            "resolved", "Resolution ready to confirm",
            "RM-SHOW-0112 (Coach B4 bay cleaning) is marked Resolved. Review before/after evidence.",
            False, ts - timedelta(minutes=25),
        ),
        (
            "staff", None, hk_user, existing_showcase["RM-SHOW-0106"],
            "sla_escalated", "Critical SLA overdue",
            "RM-SHOW-0106 (Coach B2 bio-toilet overflow) exceeded the 15m Critical SLA target.",
            False, ts - timedelta(minutes=6),
        ),
        (
            "staff", None, hk_user, existing_showcase["RM-SHOW-0108"],
            "complaint_reopened", "Passenger reopened complaint",
            "RM-SHOW-0108 (Coach B2 odour) was reopened by the passenger for drain trap cleaning.",
            False, ts - timedelta(minutes=12),
        ),
        (
            "staff", None, admin_user.username, existing_showcase["RM-SHOW-0111"],
            "sla_escalated", "Critical medical alert escalated",
            "RM-SHOW-0111 on Train 12301 Coach A2 escalated for immediate station medical response.",
            False, ts - timedelta(minutes=3),
        ),
    ]
    for r_type, pax_id, s_uname, comp_obj, ev, title, msg, is_read, n_ts in notif_specs:
        exists_q = db.query(InAppNotification).filter(
            InAppNotification.recipient_type == r_type,
            InAppNotification.complaint_id == comp_obj.complaint_id,
            InAppNotification.event == ev,
        )
        if r_type == "passenger":
            exists_q = exists_q.filter(InAppNotification.passenger_user_id == pax_id)
        else:
            exists_q = exists_q.filter(InAppNotification.staff_username == s_uname)
        if not exists_q.first():
            db.add(InAppNotification(
                recipient_type=r_type,
                passenger_user_id=pax_id,
                staff_username=s_uname,
                complaint_pk=comp_obj.id,
                complaint_id=comp_obj.complaint_id,
                event=ev,
                title=title,
                message=msg,
                is_read=is_read,
                created_at=n_ts,
            ))
            summary["notifications_added"] += 1

    # 10. Conversational Chatbot Context for primary passenger
    if not db.query(ChatbotConversation).filter(
        ChatbotConversation.conversation_id == "conv-showcase-pax-primary"
    ).first():
        db.add(ChatbotConversation(
            conversation_id="conv-showcase-pax-primary",
            passenger_user_id=primary_pax.id,
            original_description="Washroom near berth 24 in coach B3 needs cleaning",
            category="Cleanliness",
            subcategory="Dirty toilet",
            severity="High",
            priority_score=78,
            department="Housekeeping",
            train_number="12951",
            coach_number="B3",
            seat_number="24",
            journey_date=today,
            stage="track_status",
            submission_status="submitted",
            submitted_complaint_id="RM-SHOW-0101",
            current_intent="status_enquiry",
            referenced_complaint_id="RM-SHOW-0101",
            recent_messages_json=json.dumps([
                {"role": "user", "text": "What is the status of RM-SHOW-0101?"},
                {"role": "assistant", "text": f"RM-SHOW-0101 (Cleanliness, Train 12951 Coach B3) is currently In Progress with {hk_user}."},
            ]),
            created_at=ts - timedelta(minutes=8),
            updated_at=ts - timedelta(minutes=8),
        ))

    # 11. Admin Audit Logs for showcase actions
    audit_specs = [
        (admin_user.username, "incident_group_confirmed", "RM-SHOW-0103", {"incident_id": "INC-SHOW-202601", "linked_complaint": "RM-SHOW-0104"}, ts - timedelta(minutes=14)),
        (admin_user.username, "ai_prediction_corrected", "RM-SHOW-0105", {"from_category": "Other", "to_category": "Electrical", "department": "Electrical"}, ts - timedelta(minutes=35)),
        (hk_user, "complaint_resolved", "RM-SHOW-0107", {"cycle": 1, "evidence_attached": True}, ts - timedelta(minutes=18)),
        (primary_pax.email, "complaint_reopened", "RM-SHOW-0108", {"cycle": 1, "reason": "Drain trap cleaning required"}, ts - timedelta(minutes=12)),
        ("sla_monitor", "sla_escalated", "RM-SHOW-0106", {"severity": "Critical", "assigned_to": hk_user}, ts - timedelta(minutes=6)),
        (admin_user.username, "maintenance_recommendation_acknowledged", None, {"recommendation_key": "12301:A1:Electrical"}, ts - timedelta(minutes=25)),
    ]
    for actor, action, cid, details_dict, a_ts in audit_specs:
        q = db.query(AuditLog).filter(AuditLog.actor == actor, AuditLog.action == action)
        if cid is not None:
            q = q.filter(AuditLog.complaint_id == cid)
        if not q.first():
            db.add(AuditLog(
                actor=actor,
                action=action,
                complaint_id=cid,
                details=json.dumps(details_dict),
                created_at=a_ts,
            ))
            summary["audits_added"] += 1

    db.commit()
    invalidate_estimation_cache()
    summary["admin_username"] = admin_user.username
    summary["housekeeping_staff_username"] = hk_user
    summary["primary_passenger_email"] = primary_pax.email
    summary["secondary_passenger_email"] = secondary_pax.email
    return summary


def main() -> None:
    ensure_schema()
    settings = get_settings()
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        legacy_added = seed_legacy_samples(db, now=now)
        db.commit()
        showcase = seed_showcase_data(db, settings.upload_dir, now=now)
        print(
            f"Legacy demo complaints added: {legacy_added} "
            f"(skipped {len(SAMPLES) - legacy_added} existing RM-DEMO-* records)."
        )
        print(
            f"Showcase records added: {showcase['showcase_complaints_added']} complaints, "
            f"{showcase['attachments_added']} demo PNG attachments, "
            f"{showcase['staff_added']} staff/viewer accounts, "
            f"{showcase['passengers_added']} passenger accounts, "
            f"{showcase['notifications_added']} notifications, "
            f"{showcase['audits_added']} audit events."
        )
        print(
            f"Portals populated for Admin='{showcase['admin_username']}', "
            f"Staff='{showcase['housekeeping_staff_username']}', "
            f"Passengers=['{showcase['primary_passenger_email']}', '{showcase['secondary_passenger_email']}']."
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
