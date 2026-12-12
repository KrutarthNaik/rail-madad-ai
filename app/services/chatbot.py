from app.services.classifier import classify_text


def reply_to_passenger(message: str, train_number: str | None = None, coach_number: str | None = None) -> dict:
    classification = classify_text(message)
    missing = []
    if not (train_number or "").strip():
        missing.append("train number")
    if not (coach_number or "").strip():
        missing.append("coach number")

    is_emergency = classification.severity == "Critical"
    if is_emergency:
        prompt = (
            "EMERGENCY: This may be an urgent safety or medical emergency. "
            "Contact on-board railway staff (TTE/RPF) or call Railway Helpline 139 / Emergency 112 immediately — "
            "do not wait for an app response."
        )
        if missing:
            prompt += (
                " Once you have alerted emergency help, please also share your "
                + " and ".join(missing)
                + " so control staff can locate the coach."
            )
    elif missing:
        prompt = "Please provide your " + " and ".join(missing) + " so the railway team can locate the issue."
    else:
        prompt = "Thank you. I have prepared a preliminary complaint category. Please submit the complaint with any photo, video, or audio evidence you have."

    return {
        "reply": prompt,
        "detected_category": classification.category,
        "detected_severity": classification.severity,
        "suggested_department": classification.department,
        "missing_details": missing,
        "is_emergency": is_emergency,
        "disclaimer": "This assistant provides preliminary guidance; it does not replace railway staff or emergency channels.",
    }
