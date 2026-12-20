"""Search sessions by date, department, participant role, interaction type and medical term (RPT-05)."""
import re
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..access import visible_sessions_query
from ..db import get_db
from ..extract import pipeline as extraction
from ..knowledge import all_entries
from ..models import Participant, RecordingSession, Transcript, User
from ..report import service as reports
from ..security import current_user

router = APIRouter(prefix="/api/search", tags=["search"])


def expand(db: Session, q: str) -> list[str]:
    """A term also finds its abbreviations, synonyms and brand names from the glossary (CRP finds C-reactive protein)."""
    terms = {q.lower()}
    for e in all_entries(db):
        names = [e.term, *e.abbreviations, *e.synonyms]
        if q.lower() in (n.lower() for n in names):
            terms.update(n.lower() for n in names)
    return sorted(terms, key=len, reverse=True)


def snippet(text: str, at: int, length: int, pad: int = 60) -> str:
    a, b = max(0, at - pad), min(len(text), at + length + pad)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")


@router.get("")
def search(request: Request, q: str | None = Query(default=None, max_length=100), date_from: date | None = None, date_to: date | None = None,
           department: str | None = None, interaction_type: str | None = None, role: str | None = None, status: str | None = None,
           db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = visible_sessions_query(user)  # admins see nothing; clinicians their own; reviewers those assigned (PLT-01)
    if date_from:
        query = query.where(RecordingSession.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        query = query.where(RecordingSession.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    if department:
        query = query.where(RecordingSession.department == department)
    if interaction_type:
        query = query.where(RecordingSession.interaction_type == interaction_type)
    if status:
        query = query.where(RecordingSession.status == status)
    if role:
        query = query.where(RecordingSession.id.in_(select(Participant.session_id).where(Participant.role == role)))
    sessions = list(db.scalars(query.order_by(RecordingSession.created_at.desc()).limit(500)))
    terms = expand(db, q.strip()) if q and q.strip() else []
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in terms) + r")\b", re.I) if terms else None
    results = []
    for s in sessions:
        hits = []
        if pattern:
            t = db.scalar(select(Transcript).where(Transcript.session_id == s.id).order_by(Transcript.version.desc()).limit(1))
            for seg in (t.segments if t else []):
                m = None if seg.get("unclear") else pattern.search(seg["text"])
                if m:
                    hits.append({"kind": "transcript", "segment_id": seg["id"], "start": seg["start"],
                                 "snippet": snippet(seg["text"], m.start(), len(m.group(0))), "match": m.group(0)})
            e = extraction.latest_done(db, s.id)
            for i in (e.items if e else []):
                if i.review_status == "rejected":
                    continue
                if any(pattern.search(x or "") for x in (i.text, i.corrected_text, i.source_text)):
                    hits.append({"kind": "finding" if i.kind == "finding" else "action", "segment_id": i.segment_id, "type": i.type,
                                 "text": i.corrected_text or i.text, "negated": i.negated, "snippet": i.source_text})
            if not hits:
                continue
        r = reports.latest(db, s.id)
        results.append({"id": s.id, "created_at": s.created_at, "department": s.department, "interaction_type": s.interaction_type,
                        "encounter_reference": s.encounter_reference, "status": s.status.value,
                        "report_status": r.status.value if r else None,
                        "roles": sorted({p.role for p in s.participants}), "hits": hits[:8], "hit_count": len(hits)})
    audit.record(db, request, user, "view", "search", None,
                 {"has_term": bool(terms), "filters": [k for k, v in {"date_from": date_from, "date_to": date_to, "department": department,
                                                                     "interaction_type": interaction_type, "role": role, "status": status}.items() if v],
                  "results": len(results)})
    db.commit()
    return {"terms": terms, "results": results}
