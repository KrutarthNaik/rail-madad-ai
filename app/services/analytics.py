from collections import Counter
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.models import Complaint


def dashboard_metrics(db: Session) -> dict:
    total = db.query(func.count(Complaint.id)).scalar() or 0
    open_count = db.query(func.count(Complaint.id)).filter(Complaint.status.notin_(["Resolved", "Closed"])).scalar() or 0
    resolved = db.query(func.count(Complaint.id)).filter(Complaint.status == "Resolved").scalar() or 0
    categories = db.query(Complaint.category, func.count(Complaint.id)).group_by(Complaint.category).all()
    departments = db.query(Complaint.department, func.count(Complaint.id)).group_by(Complaint.department).all()
    severities = db.query(Complaint.severity, func.count(Complaint.id)).group_by(Complaint.severity).all()
    feedback = db.query(Complaint.feedback_sentiment, func.count(Complaint.id)).filter(Complaint.feedback_sentiment.isnot(None)).group_by(Complaint.feedback_sentiment).all()
    recurring = db.query(Complaint.train_number, Complaint.coach_number, Complaint.category, func.count(Complaint.id).label("count")).filter((Complaint.train_number.isnot(None)) | (Complaint.coach_number.isnot(None))).group_by(Complaint.train_number, Complaint.coach_number, Complaint.category).having(func.count(Complaint.id) >= 2).order_by(func.count(Complaint.id).desc()).limit(10).all()
    return {
        "total_complaints": total,
        "open_complaints": open_count,
        "resolved_complaints": resolved,
        "resolution_rate_percent": round((resolved / total) * 100, 1) if total else 0,
        "category_breakdown": [{"label": k, "count": v} for k, v in categories],
        "department_breakdown": [{"label": k, "count": v} for k, v in departments],
        "severity_breakdown": [{"label": k, "count": v} for k, v in severities],
        "feedback_sentiment": [{"label": k, "count": v} for k, v in feedback],
        "recurring_patterns": [
            {"train_number": t or "Not provided", "coach_number": c or "Not provided", "category": cat, "complaint_count": n,
             "recommendation": f"Review recurring {cat.lower()} complaints and consider a preventive inspection."}
            for t, c, cat, n in recurring
        ],
        "note": "Metrics are calculated from this prototype database, not official Rail Madad data.",
    }


def sentiment_of(text: str) -> str:
    positive = ["good", "great", "thank", "satisfied", "quick", "excellent", "helpful", "resolved", "happy"]
    negative = ["bad", "poor", "angry", "delay", "late", "not resolved", "unhappy", "rude", "worst", "ignored"]
    value = (text or "").lower()
    p = sum(word in value for word in positive)
    n = sum(word in value for word in negative)
    if p > n:
        return "Positive"
    if n > p:
        return "Negative"
    return "Neutral"
