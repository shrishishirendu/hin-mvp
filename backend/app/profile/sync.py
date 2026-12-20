"""Profile updates (PRF-03, PRF-04). Only an approved report changes a patient's profile: its confirmed medicines and
allergies become list entries with history, and its vitals become clinician-verified readings, each pointing to the
transcript line it came from. Re-approving an amended report replaces what that encounter contributed."""
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import ClinicalItem, Observation, PatientFact, PatientFactEvent, RecordingSession, Report, utcnow
from . import readings
from .matching import norm

STATE_KEYS = ("name", "dose", "frequency", "reaction", "status")


def aware(dt):
    """SQLite hands back naive datetimes; everything here is UTC."""
    from datetime import timezone
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


UNIT_WORDS = [(r"\bmilligrams?\b", "mg"), (r"\bmicrograms?\b", "mcg"), (r"\bgrams?\b", "g"), (r"\bmillilit(?:re|er)s?\b", "ml"),
              (r"\bunits?\b", "units"), (r"\bonce a day\b", "once daily"), (r"\btwice a day\b", "twice daily"),
              (r"\bthree times a day\b", "three times daily")]


def same_meaning(a: str | None, b: str | None) -> bool:
    """"5 milligrams" said aloud and "5 mg" typed are the same dose: not a change."""
    import re
    def canon(x):
        x = (x or "").lower().strip()
        for pat, rep in UNIT_WORDS:
            x = re.sub(pat, rep, x)
        return re.sub(r"\s+", "", x)
    return canon(a) == canon(b)


def state_of(f: PatientFact) -> dict:
    return {k: getattr(f, k) for k in STATE_KEYS}


def apply_state(f: PatientFact, state: dict) -> None:
    for k in STATE_KEYS:
        setattr(f, k, state.get(k))


def record_change(db: Session, f: PatientFact, new: dict, *, provenance: str, at, by_id=None, session_id=None, report_id=None,
                  segment_id=None, source_text=None, note=None, change: str | None = None) -> PatientFactEvent | None:
    """Add an event moving the fact to `new`. A mention that changes nothing is kept as "confirmed" (seen again)."""
    before = state_of(f) if f.events else None
    incoming = {k: v for k, v in new.items() if v is not None}
    if before:  # keep the existing wording when the new one means the same
        incoming = {k: (before[k] if k in ("dose", "frequency") and before.get(k) and same_meaning(before[k], v) else v) for k, v in incoming.items()}
    merged = {**(before or {}), **incoming}
    if change is None:
        if before is None:
            change = "added"
        elif before["status"] == "stopped" and merged["status"] == "active":
            change = "restarted"
        elif merged["status"] == "stopped" and before["status"] != "stopped":
            change = "stopped"
        elif any(merged.get(k) != before.get(k) for k in STATE_KEYS):
            change = "updated"
        else:
            change = "confirmed"
    ev = PatientFactEvent(change=change, state=merged, before=before, provenance=provenance, session_id=session_id, report_id=report_id,
                          segment_id=segment_id, source_text=source_text, note=note, by_id=by_id, at=at)
    others = [aware(e.at) for e in f.events]
    f.events.append(ev)
    if not others or aware(ev.at) >= max(others):  # an older encounter approved late adds history but does not override newer state
        apply_state(f, merged)
    return ev


def recompute(db: Session, f: PatientFact) -> None:
    """After events were removed: the fact takes the state of its latest remaining event, or goes if none remain."""
    events = sorted(f.events, key=lambda e: (aware(e.at), aware(e.created_at)))
    if not events:
        db.delete(f)
        return
    apply_state(f, events[-1].state)


def remove_encounter(db: Session, session_id: str) -> None:
    fact_ids = set(db.scalars(select(PatientFactEvent.fact_id).where(PatientFactEvent.session_id == session_id)))
    db.execute(delete(PatientFactEvent).where(PatientFactEvent.session_id == session_id))
    db.execute(delete(Observation).where(Observation.session_id == session_id))
    db.flush()
    for fid in fact_ids:
        f = db.get(PatientFact, fid)
        if f is not None:
            db.refresh(f)
            recompute(db, f)
    db.flush()


def from_report(db: Session, s: RecordingSession, r: Report, user_id: str | None) -> dict:
    """Bring an approved report's content into the session's patient profile. Returns counts for the audit log."""
    counts = {"medicines": 0, "allergies": 0, "readings": 0, "readings_skipped": 0}
    if s.patient_id is None or r is None or r.extraction_id is None:
        return counts
    remove_encounter(db, s.id)
    at = s.created_at
    items = db.scalars(select(ClinicalItem).where(ClinicalItem.extraction_id == r.extraction_id).order_by(ClinicalItem.position)).all()
    for i in items:
        if i.kind != "finding" or i.review_status in ("open", "rejected") or i.negated or i.uncertain:
            continue
        name = (i.corrected_text or i.text).strip()
        src = dict(provenance="encounter", at=at, by_id=user_id, session_id=s.id, report_id=r.id, segment_id=i.segment_id, source_text=i.source_text)
        if i.type in ("medicine", "allergy") and not i.historical:
            kind = i.type
            key = norm(name)
            f = db.scalar(select(PatientFact).where(PatientFact.patient_id == s.patient_id, PatientFact.kind == kind, PatientFact.key == key))
            if f is None:
                f = PatientFact(patient_id=s.patient_id, kind=kind, key=key, name=name, status="active")
                db.add(f)
                db.flush()
            reaction = i.detail[len("reaction: "):] if kind == "allergy" and (i.detail or "").startswith("reaction: ") else None
            record_change(db, f, {"name": name, "dose": i.dose, "frequency": i.frequency, "reaction": reaction, "status": "active"}, **src)
            counts["medicines" if kind == "medicine" else "allergies"] += 1
        elif i.type == "vital" and i.text in readings.FROM_VITAL:
            code = readings.FROM_VITAL[i.text]
            # A reviewer's correction wins: "Blood pressure 140/88" gives the numbers the transcript misheard.
            corrected = readings.NUMBER.findall(i.corrected_text or "")
            text = ("/".join(corrected[:2]) if code == "bp" else corrected[0]) if corrected else i.value
            parsed = readings.parse(code, text)
            if parsed is None or not readings.in_range(code, *parsed):
                counts["readings_skipped"] += 1
                continue
            db.add(Observation(patient_id=s.patient_id, code=code, value=parsed[0], value2=parsed[1], unit=readings.CODES[code]["unit"],
                               unit_assumed=not i.unit, observed_at=at, source="clinician_verified", session_id=s.id, report_id=r.id,
                               segment_id=i.segment_id, source_text=i.source_text, entered_by_id=user_id, verified_by_id=user_id,
                               verified_at=utcnow()))
            counts["readings"] += 1
    db.flush()
    return counts
