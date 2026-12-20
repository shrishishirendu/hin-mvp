from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import audit
from ..access import get_session_for, require_clinician_owner_or_member, visible_sessions_query
from ..db import get_db
from ..models import (ClinicalItem, Extraction, Report, ConsentStatus, Participant, RecordingSession, Role, SessionMember, SessionStatus, SpeakerAssignment,
                      Transcript, TranscriptionJob, User, utcnow)
from ..profile import service as profile
from ..storage import get_store
from ..schemas import ConsentIn, SessionCreate, SessionListItem, SessionOut
from ..security import current_user, require_roles
from ..vocab import CONSENT_METHODS, DEPARTMENTS, INTERACTION_TYPES, PARTICIPANT_ROLES

router = APIRouter(prefix="/api", tags=["sessions"])


@router.get("/vocab")
def vocab(_: User = Depends(current_user)):
    return {"departments": DEPARTMENTS, "interaction_types": INTERACTION_TYPES,
            "participant_roles": PARTICIPANT_ROLES, "consent_methods": CONSENT_METHODS}


def _consent_summary(s: RecordingSession) -> str:
    given = sum(p.consent_status == ConsentStatus.given for p in s.participants)
    declined = sum(p.consent_status == ConsentStatus.declined for p in s.participants)
    if declined:
        return "declined"
    return f"{given} of {len(s.participants)} given"


@router.get("/sessions", response_model=list[SessionListItem])
def list_sessions(status_filter: SessionStatus | None = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = visible_sessions_query(user)
    if status_filter:
        q = q.where(RecordingSession.status == status_filter)
    rows = db.scalars(q.order_by(RecordingSession.created_at.desc())).all()
    return [SessionListItem(
        id=s.id, created_at=s.created_at, department=s.department, interaction_type=s.interaction_type,
        encounter_reference=s.encounter_reference, status=s.status, participant_count=len(s.participants),
        consent_summary=_consent_summary(s), has_audio=bool(s.audio and s.audio.completed_at),
        patient_name=f"{s.patient.given_name} {s.patient.family_name}" if s.patient else None,
        patient_match=s.patient_match.status if s.patient_match else None,
    ) for s in rows]


@router.post("/sessions", response_model=SessionOut, status_code=201)
def create_session(body: SessionCreate, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(Role.clinician))):
    reviewer_id = None
    if body.reviewer_email:
        reviewer = db.scalar(select(User).where(User.email == body.reviewer_email.strip().lower(), User.role == Role.reviewer))
        if reviewer is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "reviewer_email is not an active reviewer")
        reviewer_id = reviewer.id
    s = RecordingSession(department=body.department, interaction_type=body.interaction_type,
                         encounter_reference=body.encounter_reference.strip(), created_by_id=user.id, reviewer_id=reviewer_id)
    s.participants = [Participant(position=i, display_name=p.display_name.strip(), role=p.role) for i, p in enumerate(body.participants)]
    for email in {e.strip().lower() for e in body.member_emails}:
        member = db.scalar(select(User).where(User.email == email, User.role == Role.clinician))
        if member is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{email} is not a clinician")
        if member.id != user.id:
            s.members.append(SessionMember(user_id=member.id))
    db.add(s)
    db.flush()
    profile.link_new_session(db, s, user, body.patient.model_dump() if body.patient else None, body.patient_id)
    audit.record(db, request, user, "create", "session", s.id,
                 {"patient_match": s.patient_match.status} if s.patient_match else None)
    db.commit()
    db.refresh(s)
    return s


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    audit.record(db, request, user, "view", "session", s.id)
    db.commit()
    return s


@router.put("/sessions/{session_id}/participants/{participant_id}/consent", response_model=SessionOut)
def set_consent(session_id: str, participant_id: str, body: ConsentIn, request: Request,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    if s.status not in (SessionStatus.awaiting_consent, SessionStatus.ready_to_record):
        raise HTTPException(status.HTTP_409_CONFLICT, "Consent can no longer be changed here; use consent withdrawal")
    p = next((p for p in s.participants if p.id == participant_id), None)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Participant not found")
    p.consent_status, p.consent_method = body.status, body.method
    p.consent_captured_by_id, p.consent_at = user.id, utcnow()
    if any(x.consent_status == ConsentStatus.declined for x in s.participants):
        s.status = SessionStatus.consent_declined
    elif all(x.consent_status == ConsentStatus.given for x in s.participants):
        s.status = SessionStatus.ready_to_record
    else:
        s.status = SessionStatus.awaiting_consent
    audit.record(db, request, user, "edit", "consent", p.id, {"session_id": s.id, "status": body.status.value, "method": body.method})
    db.commit()
    db.refresh(s)
    return s


class WithdrawIn(BaseModel):
    participant_id: str
    method: str


AFTER_RECORDING = {SessionStatus.recording, SessionStatus.processing, SessionStatus.ready_for_review}


@router.post("/sessions/{session_id}/withdraw-consent", response_model=SessionOut)
def withdraw_consent(session_id: str, body: WithdrawIn, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """REC-05: a participant withdraws after recording. The audio and everything made from it are deleted;
    the audit log keeps who, when and what kind of thing was removed, never the content."""
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    if body.method not in CONSENT_METHODS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"method must be one of {CONSENT_METHODS}")
    if s.status == SessionStatus.approved:
        raise HTTPException(status.HTTP_409_CONFLICT, "Approved records follow the retention policy; refer this withdrawal to the privacy officer")
    if s.status not in AFTER_RECORDING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nothing has been recorded yet; record a decline instead")
    p = next((p for p in s.participants if p.id == body.participant_id), None)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Participant not found")

    removed = {"transcript_versions": db.scalar(select(func.count()).select_from(Transcript).where(Transcript.session_id == s.id)) or 0,
               "reports": db.scalar(select(func.count()).select_from(Report).where(Report.session_id == s.id)) or 0,
               "extractions": db.scalar(select(func.count()).select_from(Extraction).where(Extraction.session_id == s.id)) or 0,
               "audio": 0, "audio_bytes": 0}
    if s.audio is not None:
        get_store().delete(s.audio.id)
        removed.update(audio=1, audio_bytes=s.audio.total_bytes or 0)
        audit.record(db, request, user, "delete", "audio", s.audio.id, {"session_id": s.id, "reason": "consent withdrawn"})
        db.delete(s.audio)
    extraction_ids = select(Extraction.id).where(Extraction.session_id == s.id)
    db.execute(delete(ClinicalItem).where(ClinicalItem.extraction_id.in_(extraction_ids)))
    for model in (Report, Extraction, Transcript, SpeakerAssignment, TranscriptionJob):
        db.execute(delete(model).where(model.session_id == s.id))
    p.consent_status, p.consent_method = ConsentStatus.withdrawn, body.method
    p.consent_captured_by_id, p.consent_at = user.id, utcnow()
    s.status = SessionStatus.withdrawn
    audit.record(db, request, user, "withdraw", "consent", p.id, {"session_id": s.id, "method": body.method, "removed": removed})
    db.commit()
    db.refresh(s)
    return s
