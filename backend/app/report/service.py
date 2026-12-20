"""Report lifecycle: generate, edit, submit, approve, amend (RPT-01..03)."""
import logging
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import settings
from ..extract import pipeline as extraction
from ..models import Report, ReportStatus, RecordingSession, Transcript, User, utcnow
from .compose import ClaudeWriter, Composer, build_sections

log = logging.getLogger(__name__)
_writer = None


def set_writer(w) -> None:
    global _writer
    _writer = w


def get_writer():
    if _writer is not None:
        return _writer
    if settings.extract_engine == "claude" or (settings.extract_engine == "auto" and os.getenv("ANTHROPIC_API_KEY")):
        return ClaudeWriter()
    return Composer()


def latest(db: Session, session_id: str) -> Report | None:
    return db.scalar(select(Report).where(Report.session_id == session_id).order_by(Report.revision.desc()).limit(1))


def revisions(db: Session, session_id: str) -> list[Report]:
    return list(db.scalars(select(Report).where(Report.session_id == session_id).order_by(Report.revision)))


def item_dicts(e) -> list[dict]:
    return [{"kind": i.kind, "type": i.type, "text": i.text, "corrected_text": i.corrected_text if i.review_status == "corrected" else None,
             "source_text": i.source_text, "segment_id": i.segment_id, "value": i.value, "unit": i.unit, "unit_missing": i.unit_missing,
             "dose": i.dose, "frequency": i.frequency, "detail": i.detail, "negated": i.negated, "uncertain": i.uncertain,
             "historical": i.historical, "owner": i.owner, "due": i.due, "review_status": i.review_status,
             "review_reasons": i.review_reasons or []}
            for i in e.items if i.review_status != "rejected"]


def compose(db: Session, s: RecordingSession) -> tuple[list[dict], int, str, int, str | None]:
    t = db.scalar(select(Transcript).where(Transcript.session_id == s.id).order_by(Transcript.version.desc()).limit(1))
    e = extraction.latest_done(db, s.id)
    items = item_dicts(e) if e else []
    roles = extraction.speaker_roles(db, s.id)
    writer = get_writer()
    engine = writer.name
    try:
        raw = writer.write(t.segments, items, roles)
    except Exception as err:  # noqa: BLE001 - the rule composer always works
        if isinstance(writer, Composer):
            raise
        log.exception("Report writer %s failed", writer.name)
        raw = Composer().write(t.segments, items, roles)
        engine = f"{Composer.name} (Claude unavailable: {type(err).__name__})"
    sections, dropped = build_sections(raw, t.segments)
    return sections, dropped, engine[:80], t.version, e.id if e else None


def generate(db: Session, s: RecordingSession, user: User | None, request=None) -> Report:
    """Make or refresh the draft. An approved report is never overwritten: it is amended instead."""
    r = latest(db, s.id)
    sections, dropped, engine, version, extraction_id = compose(db, s)
    if r is None or r.status in (ReportStatus.approved, ReportStatus.superseded):
        if r is not None:
            raise ValueError("approved")
        r = Report(session_id=s.id, revision=1, created_by_id=user.id if user else None)
        db.add(r)
    r.sections, r.dropped, r.engine, r.transcript_version, r.extraction_id = sections, dropped, engine, version, extraction_id
    # Refreshing a draft in review keeps it in review: the reviewer can bring it up to date and approve.
    r.status = ReportStatus.in_review if r.status == ReportStatus.in_review else ReportStatus.draft
    r.generated_at = utcnow()
    db.flush()
    audit.record(db, request, user, "create", "report", r.id,
                 {"session_id": s.id, "revision": r.revision, "engine": engine, "transcript_version": version,
                  "bullets": sum(len(x["bullets"]) for x in sections), "dropped_without_source": dropped})
    return r


def auto_draft(db: Session, session_id: str) -> None:
    """After extraction: draft the report if there is none, or refresh a draft nobody has touched yet."""
    s = db.get(RecordingSession, session_id)
    r = latest(db, session_id)
    if s is None:
        return
    if r is None or (r.status == ReportStatus.draft and not any(b["edited"] for x in r.sections for b in x["bullets"])):
        generate(db, s, None)


def is_stale(db: Session, r: Report) -> bool:
    """A draft is out of date when a newer extraction exists or someone has reviewed or edited items since it was made."""
    if r.status not in (ReportStatus.draft, ReportStatus.in_review):
        return False
    e = extraction.latest_done(db, r.session_id)
    if e is None:
        return False
    if e.id != r.extraction_id:
        return True
    made = r.generated_at.replace(tzinfo=None)
    return any(i.updated_at.replace(tzinfo=None) > made for i in e.items if i.updated_at)
