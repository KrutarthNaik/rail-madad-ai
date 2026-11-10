from app.services.classifier import classify_text


def reply_to_passenger(message: str, train_number: str | None = None, coach_number: str | None = None) -> dict:
    classification = classify_text(message)
    missing = []
    if not train_number:
        missing.append("train number")
    if not coach_number:
        missing.append("coach number")
    if missing:
        prompt = "Please provide your " + " and ".join(missing) + " so the railway team can locate the issue."
    elif classification.severity == "Critical":
        prompt = "This description may indicate an urgent safety or medical concern. Contact railway staff or the appropriate emergency service immediately as well; do not wait for an app response."
    else:
        prompt = "Thank you. I have prepared a preliminary complaint category. Please submit the complaint with any photo, video, or audio evidence you have."
    return {
        "reply": prompt,
        "detected_category": classification.category,
        "detected_severity": classification.severity,
        "suggested_department": classification.department,
        "missing_details": missing,
        "disclaimer": "This assistant provides preliminary guidance; it does not replace railway staff or emergency channels.",
    }
