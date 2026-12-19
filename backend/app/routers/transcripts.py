"""Transcript review: segments with timings, confidence flags, speaker roles and versioned corrections (TRN-01/02/04, SPK-01)."""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit
from ..access import get_session_for, require_clinician_owner_or_member
from ..asr.pipeline import enqueue
from ..config import settings
from ..db import get_db
from ..models import (JobStatus, Role, SessionStatus, SpeakerAssignment, Transcript, TranscriptionJob, User)
from ..security import current_user

router = APIRouter(prefix="/api/sessions/{session_id}", tags=["transcripts"])


class SegmentEdit(BaseModel):
    segment_id: str
    text: str = Field(min_length=1, max_length=5000)


class TranscriptEdit(BaseModel):
    base_version: int
    edits: list[SegmentEdit] = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=500)


class SpeakerMap(BaseModel):
    assignments: dict[str, str | None]


def flagged(segments: list[dict], threshold: float) -> int:
    n = 0
    for seg in segments:
        if seg.get("unclear"):
            n += 1
        elif not seg.get("edited"):
            n += sum(1 for w in seg.get("words", []) if w["p"] < threshold)
    return n


def _out(t: Transcript, emails: dict[str, str]) -> dict:
    return {"version": t.version, "source": t.source, "engine": t.engine, "glossary_version": t.glossary_version,
            "created_at": t.created_at, "created_by": emails.get(t.created_by_id or "", None), "note": t.note,
            "segments": t.segments, "flagged_count": flagged(t.segments, settings.low_confidence)}


def _versions(db: Session, session_id: str) -> list[Transcript]:
    return list(db.scalars(select(Transcript).where(Transcript.session_id == session_id).order_by(Transcript.version)))


def _emails(db: Session, ts: list[Transcript]) -> dict[str, str]:
    ids = {t.created_by_id for t in ts if t.created_by_id}
    return {u.id: u.email for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _can_edit(user: User) -> None:
    if user.role not in (Role.clinician, Role.reviewer):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only clinicians and reviewers on this session can correct it")


@router.get("/transcript")
def get_transcript(session_id: str, request: Request, version: int | None = None,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    job = db.scalar(select(TranscriptionJob).where(TranscriptionJob.session_id == s.id).order_by(TranscriptionJob.created_at.desc()).limit(1))
    versions = _versions(db, s.id)
    emails = _emails(db, versions)
    shown = None
    if versions:
        shown = versions[-1] if version is None else next((t for t in versions if t.version == version), None)
        if shown is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such version")
        audit.record(db, request, user, "view", "transcript", shown.id, {"session_id": s.id, "version": shown.version})
        db.commit()
    speakers = {a.speaker: a.participant_id for a in db.scalars(select(SpeakerAssignment).where(SpeakerAssignment.session_id == s.id))}
    return {
        "job": None if job is None else {"status": job.status.value, "error": job.error, "engine": job.engine,
                                         "audio_seconds": job.audio_seconds, "created_at": job.created_at,
                                         "started_at": job.started_at, "finished_at": job.finished_at},
        "low_confidence": settings.low_confidence,
        "latest_version": versions[-1].version if versions else None,
        "versions": [{"version": t.version, "source": t.source, "created_at": t.created_at,
                      "created_by": emails.get(t.created_by_id or ""), "note": t.note} for t in versions],
        "transcript": _out(shown, emails) if shown else None,
        "speakers": speakers,
    }


@router.put("/transcript")
def edit_transcript(session_id: str, body: TranscriptEdit, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _can_edit(user)
    if s.status != SessionStatus.ready_for_review:
        raise HTTPException(status.HTTP_409_CONFLICT, "The transcript can be corrected only while it is in review")
    versions = _versions(db, s.id)
    if not versions:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no transcript yet")
    latest = versions[-1]
    if body.base_version != latest.version:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Someone saved version {latest.version} since you opened it; reload and redo your change")
    segs = [dict(seg) for seg in latest.segments]
    by_id = {seg["id"]: seg for seg in segs}
    changed = []
    for e in body.edits:
        seg = by_id.get(e.segment_id)
        if seg is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown segment {e.segment_id}")
        text = e.text.strip()
        if text != seg["text"]:
            # A person's words replace the engine's: confidence marks no longer apply to this line.
            seg.update(text=text, edited=True, unclear=False, words=[])
            changed.append(seg["id"])
    if not changed:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nothing changed")
    t = Transcript(session_id=s.id, version=latest.version + 1, source="edit", engine=latest.engine,
                   glossary_version=latest.glossary_version, segments=segs, created_by_id=user.id, note=body.note)
    db.add(t)
    db.flush()
    # Content stays out of the audit log: it records who changed which lines, and when.
    audit.record(db, request, user, "edit", "transcript", t.id,
                 {"session_id": s.id, "version": t.version, "from_version": latest.version, "segments": changed})
    db.commit()
    return _out(t, {user.id: user.email})


@router.put("/speakers")
def set_speakers(session_id: str, body: SpeakerMap, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    versions = _versions(db, s.id)
    if not versions:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no transcript yet")
    labels = {seg["speaker"] for seg in versions[-1].segments}
    participants = {p.id for p in s.participants}
    for label, pid in body.assignments.items():
        if label not in labels:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown speaker {label}")
        if pid is not None and pid not in participants:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Participant is not in this session")
    for label, pid in body.assignments.items():
        db.execute(delete(SpeakerAssignment).where(SpeakerAssignment.session_id == s.id, SpeakerAssignment.speaker == label))
        if pid:
            db.add(SpeakerAssignment(session_id=s.id, speaker=label, participant_id=pid))
    audit.record(db, request, user, "edit", "speakers", s.id, {"session_id": s.id, "assignments": body.assignments})
    db.commit()
    return {a.speaker: a.participant_id for a in db.scalars(select(SpeakerAssignment).where(SpeakerAssignment.session_id == s.id))}


@router.post("/transcript/retry", status_code=202)
def retry(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    job = db.scalar(select(TranscriptionJob).where(TranscriptionJob.session_id == s.id).order_by(TranscriptionJob.created_at.desc()).limit(1))
    if s.status != SessionStatus.processing or (job and job.status != JobStatus.failed):
        raise HTTPException(status.HTTP_409_CONFLICT, "Transcription is not in a failed state")
    new = enqueue(db, s.id)
    db.flush()
    audit.record(db, request, user, "create", "transcription_job", new.id, {"session_id": s.id, "retry": True})
    db.commit()
    return {"job_id": new.id}
