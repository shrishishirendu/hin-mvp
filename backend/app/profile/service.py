"""Who sees which patient, and linking sessions to patients (PRF-02)."""
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..access import visible_sessions_query
from ..models import Patient, PatientMatch, RecordingSession, Role, User, utcnow
from . import matching


def visible_patients_query(user: User):
    """Clinicians and reviewers see the patients of the sessions they can open; clinicians also those they registered.
    Admins see none (PLT-01)."""
    if user.role == Role.admin:
        return select(Patient).where(False)
    session_patients = visible_sessions_query(user).with_only_columns(RecordingSession.patient_id).where(RecordingSession.patient_id.is_not(None))
    cond = Patient.id.in_(session_patients)
    if user.role == Role.clinician:
        cond = or_(cond, Patient.created_by_id == user.id)
    return select(Patient).where(cond)


def get_patient_for(db: Session, user: User, patient_id: str) -> Patient:
    if user.role == Role.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins cannot open patient profiles")
    p = db.scalar(visible_patients_query(user).where(Patient.id == patient_id))
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")
    return p


def create_patient(db: Session, entered: dict, user: User) -> Patient:
    p = Patient(mrn=matching.norm_mrn(entered.get("mrn")) or matching.new_mrn(db), given_name=entered["given_name"].strip(),
                family_name=entered["family_name"].strip(), date_of_birth=entered["date_of_birth"], sex=entered.get("sex"),
                created_by_id=user.id)
    db.add(p)
    db.flush()
    return p


def link_new_session(db: Session, s: RecordingSession, user: User, entered: dict | None, patient_id: str | None) -> None:
    """At session creation: pick a patient from the list, or type identifiers and let matching decide."""
    if patient_id:
        p = get_patient_for(db, user, patient_id)
        s.patient_id = p.id
        s.patient_match = PatientMatch(entered={}, status="selected", method="Chosen from the patient list", candidate_ids=[])
        return
    if not entered:
        return
    out = matching.match(db, entered.get("mrn"), entered["given_name"], entered["family_name"], entered["date_of_birth"])
    stored = {**entered, "date_of_birth": entered["date_of_birth"].isoformat()}
    if out.status == "linked":
        s.patient_id = out.patient.id
        s.patient_match = PatientMatch(entered=stored, status="linked", method=out.method, candidate_ids=[])
    elif out.status == "new":
        p = create_patient(db, entered, user)
        s.patient_id = p.id
        s.patient_match = PatientMatch(entered=stored, status="created", method=out.method, candidate_ids=[])
    else:
        s.patient_match = PatientMatch(entered=stored, status="needs_review", method=out.method, candidate_ids=[c.id for c in out.candidates])


def can_resolve(user: User, s: RecordingSession) -> None:
    if user.role not in (Role.clinician, Role.reviewer):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a clinician or reviewer on this session can link its patient")


def resolve(db: Session, s: RecordingSession, user: User, decision: str, patient_id: str | None) -> Patient:
    """A person settles an uncertain match: link to one of the candidates (or any patient they can see), or register new."""
    m = s.patient_match
    if s.patient_id is not None and (m is None or m.status != "needs_review"):
        raise HTTPException(status.HTTP_409_CONFLICT, "This session is already linked to a patient")
    if decision == "link":
        if not patient_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose the patient to link")
        allowed = set(m.candidate_ids if m else [])
        p = db.get(Patient, patient_id) if patient_id in allowed else get_patient_for(db, user, patient_id)
    else:
        if m is None or not m.entered:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "There are no identifiers to register a new patient from")
        entered = dict(m.entered)
        from datetime import date
        entered["date_of_birth"] = date.fromisoformat(entered["date_of_birth"])
        mrn = matching.norm_mrn(entered.get("mrn"))
        if mrn and db.scalar(select(Patient.id).where(Patient.mrn == mrn)):
            entered["mrn"] = None  # the typed MRN belongs to someone else: the new patient gets its own number
        p = create_patient(db, entered, user)
    s.patient_id = p.id
    if m is None:
        s.patient_match = PatientMatch(entered={}, status="selected", method="Linked by a person", candidate_ids=[])
    else:
        m.status, m.decision, m.decided_by_id, m.decided_at = "resolved", decision, user.id, utcnow()
    db.flush()
    return p
