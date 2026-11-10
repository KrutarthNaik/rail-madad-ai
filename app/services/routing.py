"""Department routing rules. Validate this mapping with railway stakeholders."""

ROUTING_CONTACTS = {
    "Housekeeping": "On-duty housekeeping supervisor",
    "Coach Maintenance": "Carriage & wagon / coach maintenance control",
    "Electrical": "On-duty electrical supervisor",
    "Water / Sanitation": "Water and sanitation supervisor",
    "Concerned Staff Supervisor": "Concerned staff's supervisory authority",
    "Railway Security / RPF- GRP as applicable": "RPF / GRP control as applicable",
    "Catering": "Catering / pantry supervisor",
    "Medical Assistance": "Railway medical assistance control",
    "Railway Emergency Control / Relevant Safety Team": "Railway emergency control",
    "General Helpdesk": "General grievance helpdesk",
}


def route_complaint(category: str, suggested_department: str) -> dict[str, str]:
    department = suggested_department or "General Helpdesk"
    return {
        "department": department,
        "routing_contact": ROUTING_CONTACTS.get(department, "Authorized railway control staff"),
        "routing_rule": "category_and_severity_mapping",
    }
