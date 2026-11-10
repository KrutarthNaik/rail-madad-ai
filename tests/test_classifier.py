from app.services.classifier import classify_text
from app.services.analytics import sentiment_of


def test_cleanliness_routing():
    result = classify_text("The washroom is dirty and garbage is overflowing")
    assert result.category == "Cleanliness"
    assert result.department == "Housekeeping"


def test_critical_urgency():
    result = classify_text("There is smoke and fire in the train coach")
    assert result.severity == "Critical"
    assert result.priority_score == 100


def test_water_supply():
    result = classify_text("There is no water in the washroom tap")
    assert result.category == "Water Supply"
    assert result.severity == "High"


def test_unknown_complaint_falls_back():
    result = classify_text("Please help me with an issue")
    assert result.category == "Other"
    assert result.department == "General Helpdesk"


def test_feedback_sentiment():
    assert sentiment_of("Thank you, the issue was resolved quickly") == "Positive"
    assert sentiment_of("Poor response, complaint not resolved") == "Negative"
    assert sentiment_of("The team visited the coach") == "Neutral"
