"""Fixed lists for session metadata (REC-01). Extend with clinical governance sign-off."""
DEPARTMENTS = [
    "General practice", "Emergency", "Cardiology", "Oncology", "Radiation oncology", "Radiology",
    "Pathology", "General medicine", "Surgery", "Paediatrics", "Nursing (ward)", "Allied health",
]
INTERACTION_TYPES = [
    "Doctor-patient consultation", "Specialist appointment", "Nurse handover", "Doctor-nurse discussion",
    "Pathology communication", "Radiology discussion", "Multidisciplinary team meeting", "Referral discussion",
]
PARTICIPANT_ROLES = ["Clinician", "Patient", "Nurse", "Carer or family", "Specialist", "Technician", "Interpreter", "Other"]
CONSENT_METHODS = ["verbal", "written", "electronic"]
UPLOAD_TYPES = {
    ".wav": {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"},
    ".mp3": {"audio/mpeg", "audio/mp3"},
    ".m4a": {"audio/mp4", "audio/x-m4a", "audio/m4a", "audio/aac"},
}
BROWSER_TYPES = {"audio/webm", "audio/ogg", "audio/mp4"}
