"""Add fictional, text-only demo complaints to the configured local database.

Run from the project directory with:
    .venv\\Scripts\\python scripts\\seed_sample_data.py

Safe to run repeatedly: records with these demo IDs are skipped.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import Base, SessionLocal, engine
from app.models import Complaint
from app.services.classifier import classify_text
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


def main() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        existing_ids = {
            row[0]
            for row in db.query(Complaint.complaint_id).filter(
                Complaint.complaint_id.in_([sample["id"] for sample in SAMPLES])
            ).all()
        }
        now = datetime.now(timezone.utc)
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
        db.commit()
        print(f"Added {added} fictional sample complaints; skipped {len(SAMPLES) - added} already-seeded records.")
        print("Demo IDs: " + ", ".join(sample["id"] for sample in SAMPLES))
    finally:
        db.close()


if __name__ == "__main__":
    main()
