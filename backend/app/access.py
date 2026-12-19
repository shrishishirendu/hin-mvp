"""Who may reach which session (PLT-01)."""
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .models import RecordingSession, Role, SessionMember, User


def visible_sessions_query(user: User):
    q = select(RecordingSession)
    if user.role == Role.clinician:
        member_ids = select(SessionMember.session_id).where(SessionMember.user_id == user.id)
        return q.where(or_(RecordingSession.created_by_id == user.id, RecordingSession.id.in_(member_ids)))
    if user.role == Role.reviewer:
        return q.where(RecordingSession.reviewer_id == user.id)
    # Admins manage users and read the audit log; they never reach session content.
    return q.where(False)


def get_session_for(db: Session, user: User, session_id: str) -> RecordingSession:
    if user.role == Role.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins cannot open sessions or play audio")
    s = db.scalar(visible_sessions_query(user).where(RecordingSession.id == session_id))
    if s is None:
        # Same answer whether it does not exist or is not yours, so IDs cannot be probed.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    return s


def require_clinician_owner_or_member(user: User) -> None:
    if user.role != Role.clinician:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a clinician on this session can do this")
