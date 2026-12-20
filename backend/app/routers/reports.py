"""Interaction reports: draft, edit, submit, approve, amend and export (RPT-01..04, PLT-04)."""
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..access import get_session_for
from ..monitoring import rules as monitor
from ..profile import sync
from ..db import get_db
from ..extract import pipeline as extraction
from ..models import Report, ReportStatus, RecordingSession, Role, SessionStatus, Transcript, User, utcnow
from ..report import service
from ..report.pdf import render
from ..security import current_user

router = APIRouter(prefix="/api/sessions/{session_id}/report", tags=["reports"])
TZ = ZoneInfo("Australia/Sydney")


class BulletEdit(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class Amend(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def _emails(db: Session, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {u.id: u.full_name + f" ({u.email})" for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def header(s: RecordingSession) -> dict:
    when = s.created_at.astimezone(TZ) if s.created_at.tzinfo else s.created_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(TZ)
    consent = "; ".join(f"{p.display_name}: {p.consent_status.value}" + (f" ({p.consent_method})" if p.consent_method else "") for p in s.participants)
    return {
        "Date": when.strftime("%d %b %Y"), "Time": when.strftime("%H:%M %Z"), "Department": s.department,
        "Interaction type": s.interaction_type, "Encounter reference": s.encounter_reference,
        "Participants": "; ".join(f"{p.display_name} ({p.role})" for p in s.participants), "Consent": consent,
    }


def approval_line(r: Report, names: dict[str, str]) -> str | None:
    if r.approved_at is None:
        return None
    at = r.approved_at.astimezone(TZ) if r.approved_at.tzinfo else r.approved_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(TZ)
    return f"Approved by {names.get(r.approved_by_id, 'a reviewer')} on {at.strftime('%d %b %Y %H:%M %Z')}" + (
        " (since amended)" if r.status == ReportStatus.superseded else "")


def _out(db: Session, s: RecordingSession, r: Report | None) -> dict:
    revs = service.revisions(db, s.id)
    names = _emails(db, {x for rv in revs for x in (rv.created_by_id, rv.submitted_by_id, rv.approved_by_id)})
    open_review = extraction.open_review_count(db, s.id)
    return {
        "header": header(s),
        "open_review": open_review,
        "revisions": [{"revision": rv.revision, "status": rv.status.value, "approved_at": rv.approved_at,
                       "approved_by": names.get(rv.approved_by_id or ""), "amendment_reason": rv.amendment_reason} for rv in revs],
        "report": None if r is None else {
            "id": r.id, "revision": r.revision, "status": r.status.value, "engine": r.engine, "sections": r.sections,
            "dropped": r.dropped, "transcript_version": r.transcript_version, "generated_at": r.generated_at,
            "stale": service.is_stale(db, r), "amendment_reason": r.amendment_reason,
            "submitted_by": names.get(r.submitted_by_id or ""), "submitted_at": r.submitted_at,
            "approved_by": names.get(r.approved_by_id or ""), "approved_at": r.approved_at,
            "approval": approval_line(r, names), "ai_draft": r.status in (ReportStatus.draft, ReportStatus.in_review),
        },
    }


def _pick(db: Session, s: RecordingSession, revision: int | None) -> Report | None:
    if revision is None:
        return service.latest(db, s.id)
    r = db.scalar(select(Report).where(Report.session_id == s.id, Report.revision == revision))
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such revision")
    return r


def _editor(user: User) -> None:
    if user.role not in (Role.clinician, Role.reviewer):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only clinicians and reviewers on this session can change the report")


def _editable(db: Session, s: RecordingSession) -> Report:
    r = service.latest(db, s.id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no report yet")
    if r.status not in (ReportStatus.draft, ReportStatus.in_review):
        raise HTTPException(status.HTTP_409_CONFLICT, "Approved reports are locked; amend it with a reason instead")
    return r


@router.get("")
def get_report(session_id: str, request: Request, revision: int | None = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    r = _pick(db, s, revision)
    if r:
        audit.record(db, request, user, "view", "report", r.id, {"session_id": s.id, "revision": r.revision})
        db.commit()
    return _out(db, s, r)


@router.post("/generate")
def generate(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _editor(user)
    if not db.scalar(select(Transcript.id).where(Transcript.session_id == s.id).limit(1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no transcript yet")
    try:
        r = service.generate(db, s, user, request)
    except ValueError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This report is approved; amend it with a reason instead")
    db.commit()
    return _out(db, s, r)


@router.patch("/bullets/{bullet_id}")
def edit_bullet(session_id: str, bullet_id: str, body: BulletEdit, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _editor(user)
    r = _editable(db, s)
    sections = [dict(x, bullets=[dict(b) for b in x["bullets"]]) for x in r.sections]
    hit = next((b for x in sections for b in x["bullets"] if b["id"] == bullet_id), None)
    if hit is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such line in the report")
    # A person's wording replaces the draft's, and keeps the draft's sources so it can still be checked.
    hit.update(text=body.text.strip(), edited=True)
    r.sections = sections
    audit.record(db, request, user, "edit", "report", r.id, {"session_id": s.id, "revision": r.revision, "bullet": bullet_id})
    db.commit()
    return _out(db, s, r)


@router.post("/submit")
def submit(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    if user.role != Role.clinician:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "A clinician on the session sends the report for review")
    r = _editable(db, s)
    if r.status != ReportStatus.draft:
        raise HTTPException(status.HTTP_409_CONFLICT, "The report is already in review")
    r.status, r.submitted_by_id, r.submitted_at = ReportStatus.in_review, user.id, utcnow()
    audit.record(db, request, user, "edit", "report", r.id, {"session_id": s.id, "revision": r.revision, "state": "in_review"})
    db.commit()
    return _out(db, s, r)


@router.post("/approve")
def approve(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    if user.role != Role.reviewer:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the session's clinical reviewer can approve")
    r = _editable(db, s)
    if r.status != ReportStatus.in_review:
        raise HTTPException(status.HTTP_409_CONFLICT, "The clinician has not sent this report for review yet")
    if (n := extraction.open_review_count(db, s.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{n} item(s) on the review list are still open")
    if service.is_stale(db, r):
        raise HTTPException(status.HTTP_409_CONFLICT, "The clinical context changed after this draft was made; regenerate it first")
    previous = db.scalar(select(Report).where(Report.session_id == s.id, Report.status == ReportStatus.approved, Report.id != r.id))
    if previous:
        previous.status = ReportStatus.superseded
    r.status, r.approved_by_id, r.approved_at = ReportStatus.approved, user.id, utcnow()
    s.status = SessionStatus.approved
    db.flush()
    profile = sync.from_report(db, s, r, user.id)  # PRF-03/04: only approved content reaches the patient's profile
    if s.patient_id:
        profile["flags"] = len(monitor.evaluate(db, s.patient_id))
    audit.record(db, request, user, "approve", "report", r.id,
                 {"session_id": s.id, "revision": r.revision, "supersedes": previous.revision if previous else None, "profile": profile})
    db.commit()
    return _out(db, s, r)


@router.post("/amend")
def amend(session_id: str, body: Amend, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    _editor(user)
    r = service.latest(db, s.id)
    if r is None or r.status != ReportStatus.approved:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an approved report is amended")
    new = Report(session_id=s.id, revision=r.revision + 1, status=ReportStatus.draft, extraction_id=r.extraction_id,
                 transcript_version=r.transcript_version, engine=r.engine, sections=r.sections, dropped=0,
                 amendment_of_id=r.id, amendment_reason=body.reason.strip(), created_by_id=user.id, generated_at=r.generated_at)
    db.add(new)
    db.flush()
    audit.record(db, request, user, "edit", "report", new.id,
                 {"session_id": s.id, "revision": new.revision, "state": "amendment", "amends": r.revision, "reason": body.reason.strip()})
    db.commit()
    return _out(db, s, new)


@router.get("/pdf")
def export_pdf(session_id: str, request: Request, revision: int | None = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    r = _pick(db, s, revision)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no report yet")
    names = _emails(db, {r.approved_by_id})
    head = header(s) | {"Report": f"revision {r.revision}" + (f", amendment: {r.amendment_reason}" if r.amendment_reason else ""),
                        "Status": r.status.value.replace("_", " ")}
    data = render(head, r.sections, r.status.value, approval_line(r, names))
    audit.record(db, request, user, "export", "report", r.id, {"session_id": s.id, "revision": r.revision, "format": "pdf", "status": r.status.value})
    db.commit()
    name = f"report-{s.encounter_reference}-r{r.revision}{'' if r.status == ReportStatus.approved else '-DRAFT'}.pdf".replace(" ", "_")
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})
