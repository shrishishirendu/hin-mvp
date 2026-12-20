"""Extraction jobs: run an extractor over one transcript version, keep only grounded items, mark what needs review (CTX-01..05)."""
import logging
import os
import re

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import audit
from ..config import settings
from ..knowledge import all_entries, current_version
from ..models import (ClinicalItem, Extraction, JobStatus, Participant, RecordingSession, SessionStatus, SpeakerAssignment,
                      Transcript, utcnow)
from .base import Extractor, Item
from .rules import Index, RuleExtractor

log = logging.getLogger(__name__)

GLOSSARY_CHECKED = {"medicine", "allergy", "condition", "symptom", "investigation", "procedure", "finding"}
_extractor: Extractor | None = None


def set_extractor(e: Extractor | None) -> None:
    global _extractor
    _extractor = e


def get_extractor() -> Extractor:
    if _extractor is not None:
        return _extractor
    choice = settings.extract_engine
    if choice == "claude" or (choice == "auto" and os.getenv("ANTHROPIC_API_KEY")):
        from .claude import ClaudeExtractor
        return ClaudeExtractor()
    return RuleExtractor()


def enqueue(db: Session, session_id: str, transcript_version: int, user_id: str | None = None) -> Extraction:
    e = Extraction(session_id=session_id, transcript_version=transcript_version, requested_by_id=user_id)
    db.add(e)
    return e


def latest(db: Session, session_id: str) -> Extraction | None:
    return db.scalar(select(Extraction).where(Extraction.session_id == session_id).order_by(Extraction.created_at.desc()).limit(1))


def latest_done(db: Session, session_id: str, before: str | None = None) -> Extraction | None:
    q = select(Extraction).where(Extraction.session_id == session_id, Extraction.status == JobStatus.done)
    if before:
        q = q.where(Extraction.id != before)
    return db.scalar(q.order_by(Extraction.created_at.desc()).limit(1))


def open_review_count(db: Session, session_id: str) -> int:
    """Items still waiting on a reviewer. A report cannot be approved while this is above zero (CTX-05)."""
    e = latest_done(db, session_id)
    return 0 if e is None else sum(1 for i in e.items if i.review_status == "open")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def ground(item: Item, segments: dict[str, dict]) -> bool:
    """The item's quote must be in the line it points to. A case or spacing difference is fixed to the line's own words."""
    seg = segments.get(item.segment_id)
    if seg is None or seg.get("unclear") or not item.source_text.strip():
        return False
    text, quote = seg["text"], _norm(item.source_text)
    if quote in text:
        item.source_text = quote
        return True
    m = re.search(r"\s+".join(re.escape(w) for w in quote.split()), text, re.I)
    if m:
        item.source_text = m.group(0)
        return True
    return False


def asr_confidence(item: Item, seg: dict) -> float | None:
    """Lowest speech-to-text word probability among the quoted words; None when the line was typed by a person."""
    wanted = {re.sub(r"\W", "", w).lower() for w in item.source_text.split()}
    ps = [w["p"] for w in seg.get("words", []) if re.sub(r"\W", "", w["text"]).lower() in wanted]
    return min(ps) if ps else None


def review_reasons(item: Item, index: Index, threshold: float) -> tuple[bool | None, list[str]]:
    reasons, in_glossary = [], None
    if item.kind == "finding" and item.type in GLOSSARY_CHECKED:
        names = [item.text, item.source_text]
        in_glossary = any(index.is_known(n) for n in names) or bool(index.find(item.source_text))
        if not in_glossary:
            reasons.append("not in the glossary")
    if item.confidence < threshold:
        reasons.append(f"low confidence ({item.confidence:.2f})")
    if item.type == "medicine" and item.dose and item.unit_missing:
        reasons.append("dose said without a unit")
    return in_glossary, reasons


def _key(i) -> tuple:
    return (i.kind, i.type, i.text.lower(), _norm(i.source_text).lower(), i.segment_id)


def claim_next(db: Session) -> str | None:
    job_id = db.scalar(select(Extraction.id).where(Extraction.status == JobStatus.queued).order_by(Extraction.created_at).limit(1))
    if job_id is None:
        return None
    res = db.execute(update(Extraction).where(Extraction.id == job_id, Extraction.status == JobStatus.queued)
                     .values(status=JobStatus.running, started_at=utcnow()))
    db.commit()
    return job_id if res.rowcount == 1 else None


def _fail(db: Session, e: Extraction, message: str) -> None:
    e.status, e.error, e.finished_at = JobStatus.failed, message[:1000], utcnow()
    db.commit()


def speaker_roles(db: Session, session_id: str) -> dict[str, str]:
    rows = db.execute(select(SpeakerAssignment.speaker, Participant.role).join(Participant, Participant.id == SpeakerAssignment.participant_id)
                      .where(SpeakerAssignment.session_id == session_id)).all()
    return {label: role for label, role in rows}


def run(db: Session, extraction_id: str) -> None:
    e = db.get(Extraction, extraction_id)
    s = db.get(RecordingSession, e.session_id)
    t = db.scalar(select(Transcript).where(Transcript.session_id == e.session_id, Transcript.version == e.transcript_version))
    if s is None or t is None or s.status in (SessionStatus.withdrawn,):
        return _fail(db, e, "There is no transcript to extract from")
    entries = all_entries(db)
    glossary_version = current_version(db)
    roles = speaker_roles(db, s.id)
    extractor = get_extractor()
    engine_name = extractor.name
    try:
        result = extractor.extract(t.segments, roles, entries)
    except Exception as err:  # noqa: BLE001 - fall back to rules so the clinician still gets a draft
        log.exception("Extractor %s failed for %s", extractor.name, extraction_id)
        if isinstance(extractor, RuleExtractor):
            db.rollback()
            return _fail(db, db.get(Extraction, extraction_id), f"{type(err).__name__}: {err}")
        result = RuleExtractor().extract(t.segments, roles, entries)
        engine_name = f"{RuleExtractor.name} (Claude unavailable: {type(err).__name__})"

    segments = {seg["id"]: seg for seg in t.segments}
    index = Index(entries)
    previous = latest_done(db, s.id, before=e.id)
    carried = {_key(i): i for i in previous.items} if previous else {}
    kept, dropped = [], 0
    for item in result.items:
        if not ground(item, segments):
            dropped += 1
            continue
        asr = asr_confidence(item, segments[item.segment_id])
        if asr is not None:
            item.confidence = min(item.confidence, asr)
        item.confidence = round(max(0.0, min(1.0, item.confidence)), 2)
        kept.append(item)

    db.refresh(s)
    if s.status == SessionStatus.withdrawn:
        return _fail(db, e, "Consent was withdrawn; nothing was kept")
    for pos, item in enumerate(kept):
        in_glossary, reasons = review_reasons(item, index, settings.review_confidence)
        row = ClinicalItem(extraction_id=e.id, position=pos, kind=item.kind, type=item.type, text=item.text[:300],
                           source_text=item.source_text[:1000], segment_id=item.segment_id, value=item.value, unit=item.unit,
                           unit_missing=item.unit_missing, dose=item.dose, frequency=item.frequency, detail=item.detail,
                           negated=item.negated, uncertain=item.uncertain, historical=item.historical, confidence=item.confidence,
                           in_glossary=in_glossary, review_status="open" if reasons else "none", review_reasons=reasons,
                           owner=item.owner, due=item.due)
        old = carried.get(_key(row))
        if old is not None:  # a person's decisions survive a re-run when the same item comes back
            if old.review_status in ("confirmed", "corrected", "rejected"):
                row.review_status, row.corrected_text = old.review_status, old.corrected_text
                row.reviewed_by_id, row.reviewed_at = old.reviewed_by_id, old.reviewed_at
            if row.kind == "action" and (old.edited or old.confirmed):
                row.text, row.owner, row.due, row.edited = old.text, old.owner, old.due, old.edited
                row.confirmed, row.confirmed_by_id, row.confirmed_at = old.confirmed, old.confirmed_by_id, old.confirmed_at
        db.add(row)
    sug = result.suggestion
    e.suggestion = None if sug is None else {"department": sug.department, "interaction_type": sug.interaction_type,
                                              "confidence": round(sug.confidence, 2), "reason": sug.reason, "decided": None}
    if e.suggestion and previous and previous.suggestion and previous.suggestion.get("decided") and \
            (previous.suggestion["department"], previous.suggestion["interaction_type"]) == (sug.department, sug.interaction_type):
        e.suggestion["decided"] = previous.suggestion["decided"]
    e.engine, e.glossary_version, e.dropped = engine_name[:80], glossary_version, dropped
    e.status, e.finished_at = JobStatus.done, utcnow()
    db.flush()
    findings = sum(1 for i in kept if i.kind == "finding")
    audit.record(db, None, None, "create", "extraction", e.id,
                 {"session_id": s.id, "transcript_version": t.version, "engine": e.engine, "findings": findings,
                  "actions": len(kept) - findings, "dropped": dropped, "glossary_version": glossary_version})
    db.flush()
    from ..report.service import auto_draft
    try:
        with db.begin_nested():
            auto_draft(db, s.id)  # the report draft follows the clinical context (RPT-01)
    except Exception:  # noqa: BLE001 - a report problem must not lose the extraction
        log.exception("Report draft failed for session %s", s.id)
    db.commit()


def process_pending(db_factory, limit: int | None = None) -> int:
    done = 0
    while limit is None or done < limit:
        with db_factory() as db:
            job_id = claim_next(db)
            if job_id is None:
                return done
            run(db, job_id)
        done += 1
    return done


def recover(db: Session) -> None:
    db.execute(update(Extraction).where(Extraction.status == JobStatus.running).values(status=JobStatus.queued, started_at=None))
