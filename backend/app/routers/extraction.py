"""Clinical context: findings, actions, suggested metadata and the review list (CTX-01..05)."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..access import get_session_for, require_clinician_owner_or_member
from ..db import get_db
from ..extract import pipeline
from ..models import ClinicalItem, Extraction, JobStatus, RecordingSession, Role, SessionStatus, Transcript, User, utcnow
from ..security import current_user

router = APIRouter(prefix="/api/sessions/{session_id}/extraction", tags=["extraction"])


class ActionEdit(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=300)
    owner: str | None = Field(default=None, min_length=1, max_length=80)
    due: str | None = Field(default=None, min_length=1, max_length=80)


class Confirm(BaseModel):
    confirmed: bool = True


class ReviewDecision(BaseModel):
    decision: Literal["confirm", "correct", "reject"]
    text: str | None = Field(default=None, min_length=1, max_length=300)


class SuggestionDecision(BaseModel):
    decision: Literal["accept", "keep"]


def _can_edit(user: User, s: RecordingSession) -> None:
    if user.role not in (Role.clinician, Role.reviewer):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only clinicians and reviewers on this session can change this")
    if s.status != SessionStatus.ready_for_review:
        raise HTTPException(status.HTTP_409_CONFLICT, "Clinical context can be changed only while the session is in review")


def _item_out(i: ClinicalItem, emails: dict[str, str]) -> dict:
    return {
        "id": i.id, "kind": i.kind, "type": i.type, "text": i.text, "source_text": i.source_text, "segment_id": i.segment_id,
        "value": i.value, "unit": i.unit, "unit_missing": i.unit_missing, "dose": i.dose, "frequency": i.frequency,
        "detail": i.detail, "negated": i.negated, "uncertain": i.uncertain, "historical": i.historical,
        "confidence": i.confidence, "in_glossary": i.in_glossary, "review_status": i.review_status,
        "review_reasons": i.review_reasons or [], "corrected_text": i.corrected_text,
        "reviewed_by": emails.get(i.reviewed_by_id or ""), "reviewed_at": i.reviewed_at,
        "owner": i.owner, "due": i.due, "edited": i.edited, "confirmed": i.confirmed,
        "confirmed_by": emails.get(i.confirmed_by_id or ""), "confirmed_at": i.confirmed_at,
    }


def _latest_transcript_version(db: Session, session_id: str) -> int | None:
    return db.scalar(select(Transcript.version).where(Transcript.session_id == session_id).order_by(Transcript.version.desc()).limit(1))


def _state(db: Session, s: RecordingSession) -> dict:
    e = pipeline.latest(db, s.id)
    shown = e if e is None or e.status == JobStatus.done else pipeline.latest_done(db, s.id)
    latest_version = _latest_transcript_version(db, s.id)
    items = list(shown.items) if shown else []
    ids = {x for i in items for x in (i.reviewed_by_id, i.confirmed_by_id) if x}
    emails = {u.id: u.email for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    out = [_item_out(i, emails) for i in items]
    return {
        "job": None if e is None else {"id": e.id, "status": e.status.value, "error": e.error, "engine": e.engine,
                                       "transcript_version": e.transcript_version, "created_at": e.created_at,
                                       "finished_at": e.finished_at},
        "extraction": None if shown is None else {
            "id": shown.id, "engine": shown.engine, "transcript_version": shown.transcript_version,
            "glossary_version": shown.glossary_version, "finished_at": shown.finished_at, "dropped": shown.dropped,
            "stale": latest_version is not None and shown.transcript_version < latest_version},
        "latest_transcript_version": latest_version,
        "findings": [i for i in out if i["kind"] == "finding"],
        "actions": [i for i in out if i["kind"] == "action"],
        "open_review": sum(1 for i in out if i["review_status"] == "open"),
        "suggestion": shown.suggestion if shown else None,
        "metadata": {"department": s.department, "interaction_type": s.interaction_type},
    }


def _editable_item(db: Session, s: RecordingSession, item_id: str) -> ClinicalItem:
    shown = pipeline.latest_done(db, s.id)
    item = db.get(ClinicalItem, item_id)
    if shown is None or item is None or item.extraction_id != shown.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found in the current extraction")
    return item


@router.get("")
def get_extraction(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    state = _state(db, s)
    if state["extraction"]:
        audit.record(db, request, user, "view", "extraction", state["extraction"]["id"], {"session_id": s.id})
        db.commit()
    return state


@router.post("/run", status_code=202)
def rerun(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _can_edit(user, s)
    version = _latest_transcript_version(db, s.id)
    if version is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no transcript yet")
    e = pipeline.latest(db, s.id)
    if e is not None and e.status in (JobStatus.queued, JobStatus.running):
        raise HTTPException(status.HTTP_409_CONFLICT, "Extraction is already running")
    new = pipeline.enqueue(db, s.id, version, user.id)
    db.flush()
    audit.record(db, request, user, "create", "extraction", new.id, {"session_id": s.id, "transcript_version": version, "rerun": True})
    db.commit()
    return {"id": new.id, "transcript_version": version}


@router.patch("/items/{item_id}")
def edit_action(session_id: str, item_id: str, body: ActionEdit, request: Request,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _can_edit(user, s)
    item = _editable_item(db, s, item_id)
    if item.kind != "action":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Only actions are edited here; use the review list for findings")
    changed = [f for f in ("text", "owner", "due") if getattr(body, f) is not None and getattr(body, f).strip() != getattr(item, f)]
    for f in changed:
        setattr(item, f, getattr(body, f).strip())
    if changed:
        item.edited = True
        audit.record(db, request, user, "edit", "clinical_item", item.id, {"session_id": s.id, "fields": changed})
    db.commit()
    return _state(db, s)


@router.post("/items/{item_id}/confirm")
def confirm_action(session_id: str, item_id: str, body: Confirm, request: Request,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _can_edit(user, s)
    item = _editable_item(db, s, item_id)
    if item.kind != "action":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Only actions are confirmed by tick")
    item.confirmed = body.confirmed
    item.confirmed_by_id, item.confirmed_at = (user.id, utcnow()) if body.confirmed else (None, None)
    audit.record(db, request, user, "edit", "clinical_item", item.id, {"session_id": s.id, "confirmed": body.confirmed})
    db.commit()
    return _state(db, s)


@router.post("/items/{item_id}/review")
def review_item(session_id: str, item_id: str, body: ReviewDecision, request: Request,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _can_edit(user, s)
    item = _editable_item(db, s, item_id)
    if item.review_status == "none":
        raise HTTPException(status.HTTP_409_CONFLICT, "This item is not on the review list")
    if body.decision == "correct" and not body.text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give the corrected wording")
    item.review_status = {"confirm": "confirmed", "correct": "corrected", "reject": "rejected"}[body.decision]
    item.corrected_text = body.text.strip() if body.decision == "correct" else None
    item.reviewed_by_id, item.reviewed_at = user.id, utcnow()
    audit.record(db, request, user, "edit", "clinical_item", item.id, {"session_id": s.id, "review": item.review_status})
    db.commit()
    return _state(db, s)


@router.post("/suggestion")
def decide_suggestion(session_id: str, body: SuggestionDecision, request: Request,
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    """CTX-04: the metadata entered at the start (REC-01) stands unless a clinician accepts the suggestion."""
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    _can_edit(user, s)
    e = pipeline.latest_done(db, s.id)
    if e is None or not e.suggestion:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no suggestion")
    sug = dict(e.suggestion)
    detail = {"session_id": s.id, "decision": body.decision}
    if body.decision == "accept":
        detail.update({"from": {"department": s.department, "interaction_type": s.interaction_type},
                       "to": {"department": sug["department"], "interaction_type": sug["interaction_type"]}})
        s.department, s.interaction_type = sug["department"], sug["interaction_type"]
    sug["decided"] = "accepted" if body.decision == "accept" else "kept"
    e.suggestion = sug
    audit.record(db, request, user, "edit", "session_metadata", s.id, detail)
    db.commit()
    return _state(db, s)
