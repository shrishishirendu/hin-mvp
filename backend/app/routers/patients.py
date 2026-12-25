"""Patient health profile (PRF-01..04): patients, matching review, medicines and allergies, readings and timeline."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..access import get_session_for, visible_sessions_query
from ..db import get_db
from ..models import (Observation, Patient, PatientFact, PatientFactEvent, PatientMatch, RecordingSession, Report, ReportStatus,
                      Role, User, utcnow)
from ..escalation import service as alerts
from ..monitoring import rules as monitor
from ..profile import matching, readings, service, sync
from ..report import service as reports
from ..schemas import PatientIn
from ..security import current_user, require_roles

router = APIRouter(prefix="/api", tags=["patients"])


def aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def brief(p: Patient) -> dict:
    return {"id": p.id, "mrn": p.mrn, "given_name": p.given_name, "family_name": p.family_name,
            "date_of_birth": p.date_of_birth.isoformat(), "sex": p.sex}


def _names(db: Session, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _visible_session_ids(db: Session, user: User) -> set[str]:
    return set(db.scalars(visible_sessions_query(user).with_only_columns(RecordingSession.id)))


# ---- patients -------------------------------------------------------------------------------------------------------

@router.get("/patients")
def list_patients(q: str | None = Query(default=None, max_length=100), db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = service.visible_patients_query(user)
    if q and q.strip():
        t = f"%{q.strip()}%"
        query = query.where(or_(Patient.given_name.ilike(t), Patient.family_name.ilike(t), Patient.mrn.ilike(t)))
    rows = db.scalars(query.order_by(Patient.family_name, Patient.given_name).limit(200)).all()
    out = []
    for p in rows:
        sessions = db.scalars(select(RecordingSession).where(RecordingSession.patient_id == p.id).order_by(RecordingSession.created_at.desc())).all()
        out.append({**brief(p), "encounters": len(sessions), "last_encounter": sessions[0].created_at if sessions else None})
    return out


class NewPatient(PatientIn):
    confirm_new: bool = False  # register even though a similar patient exists (audited)


@router.post("/patients", status_code=201)
def create_patient(body: NewPatient, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician))):
    out = matching.match(db, body.mrn, body.given_name, body.family_name, body.date_of_birth)
    if out.status == "linked":
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": f"This patient is already registered ({out.method.lower()})",
                                                       "candidates": [brief(out.patient)]})
    if out.status == "needs_review" and (not body.confirm_new or any(c.mrn == matching.norm_mrn(body.mrn) for c in out.candidates)):
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": out.method, "candidates": [brief(c) for c in out.candidates]})
    p = service.create_patient(db, body.model_dump(), user)
    audit.record(db, request, user, "create", "patient", p.id,
                 {"despite_similar": len(out.candidates) if out.status == "needs_review" else 0})
    db.commit()
    return brief(p)


@router.get("/patients/{patient_id}")
def get_patient(patient_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    p = service.get_patient_for(db, user, patient_id)
    visible = _visible_session_ids(db, user)
    facts = db.scalars(select(PatientFact).where(PatientFact.patient_id == p.id).order_by(PatientFact.kind, PatientFact.status, PatientFact.name)).all()
    obs = db.scalars(select(Observation).where(Observation.patient_id == p.id).order_by(Observation.observed_at.desc())).all()
    names = _names(db, {e.by_id for f in facts for e in f.events} | {o.entered_by_id for o in obs} | {o.verified_by_id for o in obs})
    sessions = db.scalars(select(RecordingSession).where(RecordingSession.patient_id == p.id).order_by(RecordingSession.created_at.desc())).all()
    audit.record(db, request, user, "view", "patient", p.id)
    db.commit()
    return {
        "patient": brief(p),
        "encounters": [_encounter(db, s, s.id in visible) for s in sessions],
        "medicines": [_fact(f, names, visible) for f in facts if f.kind == "medicine"],
        "allergies": [_fact(f, names, visible) for f in facts if f.kind == "allergy"],
        "readings": [_reading(o, names, o.session_id in visible if o.session_id else True) for o in obs],
        "codes": {k: {"label": v["label"], "unit": v["unit"], "pair": bool(v.get("pair"))} for k, v in readings.CODES.items()},
        "sources": readings.SOURCES,
    }


def _source(session_id, segment_id, source_text, visible: bool) -> dict | None:
    if not session_id:
        return None
    return {"session_id": session_id, "segment_id": segment_id, "quote": source_text if visible else None, "visible": visible}


def _encounter(db: Session, s: RecordingSession, visible: bool) -> dict:
    r = reports.latest(db, s.id)
    return {"session_id": s.id, "at": s.created_at, "department": s.department, "interaction_type": s.interaction_type,
            "status": s.status.value, "report_status": r.status.value if r else None, "visible": visible,
            "encounter_reference": s.encounter_reference if visible else None}


def _fact(f: PatientFact, names: dict, visible: set) -> dict:
    return {"id": f.id, "kind": f.kind, "name": f.name, "dose": f.dose, "frequency": f.frequency, "reaction": f.reaction,
            "status": f.status, "updated_at": f.updated_at,
            "history": [{"id": e.id, "change": e.change, "state": e.state, "before": e.before, "provenance": e.provenance,
                         "at": e.at, "by": names.get(e.by_id or ""), "note": e.note,
                         "source": _source(e.session_id, e.segment_id, e.source_text, e.session_id in visible)}
                        for e in sorted(f.events, key=lambda e: aware(e.at), reverse=True)]}


def _reading(o: Observation, names: dict, visible: bool) -> dict:
    c = readings.CODES[o.code]
    return {"id": o.id, "code": o.code, "label": c["label"], "value": readings.fmt(o.code, o.value, o.value2), "unit": o.unit,
            "unit_assumed": o.unit_assumed, "observed_at": o.observed_at, "source": o.source,
            "source_label": readings.label(o.source, o.verified_by_id is not None), "device": o.device, "note": o.note,
            "entered_by": names.get(o.entered_by_id or ""), "verified_by": names.get(o.verified_by_id or ""), "verified_at": o.verified_at,
            "origin": _source(o.session_id, o.segment_id, o.source_text, visible)}


# ---- medicines and allergies (PRF-03) --------------------------------------------------------------------------------

class FactIn(BaseModel):
    kind: Literal["medicine", "allergy"]
    name: str = Field(min_length=1, max_length=200)
    dose: str | None = Field(default=None, max_length=80)
    frequency: str | None = Field(default=None, max_length=80)
    reaction: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=300)


class FactChange(BaseModel):
    status: Literal["active", "stopped"] | None = None
    dose: str | None = Field(default=None, max_length=80)
    frequency: str | None = Field(default=None, max_length=80)
    reaction: str | None = Field(default=None, max_length=200)
    note: str = Field(min_length=3, max_length=300)  # why: every manual change says why


@router.post("/patients/{patient_id}/facts", status_code=201)
def add_fact(patient_id: str, body: FactIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician))):
    p = service.get_patient_for(db, user, patient_id)
    key = matching.norm(body.name)
    f = db.scalar(select(PatientFact).where(PatientFact.patient_id == p.id, PatientFact.kind == body.kind, PatientFact.key == key))
    if f is None:
        f = PatientFact(patient_id=p.id, kind=body.kind, key=key, name=body.name.strip(), status="active")
        db.add(f)
        db.flush()
    ev = sync.record_change(db, f, {"name": body.name.strip(), "dose": body.dose, "frequency": body.frequency, "reaction": body.reaction,
                                    "status": "active"}, provenance="clinician_entered", at=utcnow(), by_id=user.id, note=body.note)
    audit.record(db, request, user, "create" if ev.change == "added" else "edit", body.kind, f.id, {"patient_id": p.id, "change": ev.change})
    db.commit()
    return {"id": f.id, "change": ev.change}


@router.post("/patients/{patient_id}/facts/{fact_id}/change")
def change_fact(patient_id: str, fact_id: str, body: FactChange, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_roles(Role.clinician))):
    p = service.get_patient_for(db, user, patient_id)
    f = db.get(PatientFact, fact_id)
    if f is None or f.patient_id != p.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not on this patient's list")
    new = {k: v for k, v in body.model_dump(exclude={"note"}).items() if v is not None}
    if not new:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nothing to change")
    ev = sync.record_change(db, f, new, provenance="clinician_entered", at=utcnow(), by_id=user.id, note=body.note.strip())
    audit.record(db, request, user, "edit", f.kind, f.id, {"patient_id": p.id, "change": ev.change})
    db.commit()
    return {"id": f.id, "change": ev.change, "status": f.status}


# ---- readings (PRF-04) -----------------------------------------------------------------------------------------------

class ReadingIn(BaseModel):
    code: str
    value: float
    value2: float | None = None
    observed_at: datetime
    source: Literal["patient_reported", "device", "imported", "clinician_verified"]
    device: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=300)


@router.post("/patients/{patient_id}/readings", status_code=201)
def add_reading(patient_id: str, body: ReadingIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician))):
    p = service.get_patient_for(db, user, patient_id)
    if body.code not in readings.CODES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"code must be one of {sorted(readings.CODES)}")
    pair = readings.CODES[body.code].get("pair")
    if bool(pair) != (body.value2 is not None):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Blood pressure needs both numbers; other readings take one")
    if not readings.in_range(body.code, body.value, body.value2):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That value is outside the possible range; check the unit")
    if body.source == "device" and not (body.device or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Name the device for a device reading")
    observed = aware(body.observed_at)
    if observed > utcnow():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A reading cannot be in the future")
    o = Observation(patient_id=p.id, code=body.code, value=body.value, value2=body.value2, unit=readings.CODES[body.code]["unit"],
                    observed_at=observed, source=body.source, device=(body.device or "").strip() or None, note=body.note,
                    entered_by_id=user.id,
                    verified_by_id=user.id if body.source == "clinician_verified" else None,
                    verified_at=utcnow() if body.source == "clinician_verified" else None)
    db.add(o)
    db.flush()
    red, guidance = alerts.on_reading(db, o)
    flags = monitor.evaluate(db, p.id)
    audit.record(db, request, user, "create", "reading", o.id, {"patient_id": p.id, "code": o.code, "source": o.source, "flags": len(flags),
                                                                 "red_flag": bool(red)})
    db.commit()
    return {"id": o.id, "new_flags": len(flags), "alert_id": red.id if red else None, "emergency": guidance}


@router.post("/patients/{patient_id}/readings/{reading_id}/verify")
def verify_reading(patient_id: str, reading_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician))):
    p = service.get_patient_for(db, user, patient_id)
    o = db.get(Observation, reading_id)
    if o is None or o.patient_id != p.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such reading")
    if o.verified_by_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already verified")
    o.verified_by_id, o.verified_at = user.id, utcnow()
    audit.record(db, request, user, "approve", "reading", o.id, {"patient_id": p.id, "source": o.source})
    db.commit()
    return {"id": o.id, "source_label": readings.label(o.source, True)}


# ---- timeline (PRF-01) -----------------------------------------------------------------------------------------------

@router.get("/patients/{patient_id}/timeline")
def timeline(patient_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Everything known about the patient, newest first, each entry pointing to where it came from."""
    p = service.get_patient_for(db, user, patient_id)
    visible = _visible_session_ids(db, user)
    entries: list[dict] = []
    for s in db.scalars(select(RecordingSession).where(RecordingSession.patient_id == p.id)):
        e = _encounter(db, s, s.id in visible)
        entries.append({"kind": "encounter", "at": s.created_at, "title": f"{s.interaction_type}, {s.department}", **e,
                        "source": {"session_id": s.id, "segment_id": None, "quote": None, "visible": s.id in visible}})
        for r in db.scalars(select(Report).where(Report.session_id == s.id, Report.approved_at.is_not(None))):
            entries.append({"kind": "report", "at": r.approved_at, "title": f"Report revision {r.revision} approved"
                            + (f" (amendment: {r.amendment_reason})" if r.amendment_reason and s.id in visible else ""),
                            "status": r.status.value, "source": {"session_id": s.id, "segment_id": None, "quote": None, "visible": s.id in visible}})
    facts = db.scalars(select(PatientFact).where(PatientFact.patient_id == p.id)).all()
    obs = db.scalars(select(Observation).where(Observation.patient_id == p.id)).all()
    names = _names(db, {e.by_id for f in facts for e in f.events} | {o.entered_by_id for o in obs} | {o.verified_by_id for o in obs})
    for f in facts:
        for ev in f.events:
            st = ev.state
            detail = ", ".join(x for x in (st.get("dose"), st.get("frequency"), st.get("reaction") and f"reaction: {st['reaction']}") if x)
            entries.append({"kind": f.kind, "at": ev.at, "title": f"{f.kind.capitalize()} {ev.change}: {st.get('name')}" + (f" ({detail})" if detail else ""),
                            "change": ev.change, "provenance": ev.provenance, "by": names.get(ev.by_id or ""), "note": ev.note,
                            "source": _source(ev.session_id, ev.segment_id, ev.source_text, ev.session_id in visible)})
    for o in obs:
        r = _reading(o, names, o.session_id in visible if o.session_id else True)
        entries.append({"kind": "reading", "at": o.observed_at, "title": f"{r['label']} {r['value']} {r['unit']}",
                        "source_label": r["source_label"], "device": o.device, "unit_assumed": o.unit_assumed, "code": o.code,
                        "by": r["entered_by"], "source": r["origin"]})
    entries.sort(key=lambda e: aware(e["at"]), reverse=True)
    audit.record(db, request, user, "view", "patient_timeline", p.id, {"entries": len(entries)})
    db.commit()
    return {"patient": brief(p), "entries": entries}


# ---- matching review (PRF-02) ----------------------------------------------------------------------------------------

@router.get("/patient-matches")
def open_matches(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(visible_sessions_query(user).join(PatientMatch, PatientMatch.session_id == RecordingSession.id)
                      .where(PatientMatch.status == "needs_review").order_by(RecordingSession.created_at.desc())).all()
    return [_match_out(db, s) for s in rows]


def _match_out(db: Session, s: RecordingSession) -> dict:
    m = s.patient_match
    cands = [db.get(Patient, c) for c in (m.candidate_ids if m else [])]
    out = {"session_id": s.id, "created_at": s.created_at, "department": s.department, "interaction_type": s.interaction_type,
           "encounter_reference": s.encounter_reference, "patient": brief(s.patient) if s.patient else None}
    if m is None:
        return {**out, "status": None}
    names = _names(db, {m.decided_by_id})
    entered = {k: v for k, v in (m.entered or {}).items() if v}
    return {**out, "status": m.status, "method": m.method, "entered": entered,
            "candidates": [{**brief(c), "differs": [k for k in ("mrn", "given_name", "family_name", "date_of_birth")
                                                    if entered.get(k) and matching.norm(str(entered[k])) != matching.norm(str(brief(c)[k]))]}
                           for c in cands if c],
            "decision": m.decision, "decided_by": names.get(m.decided_by_id or ""), "decided_at": m.decided_at}


@router.get("/sessions/{session_id}/patient-match")
def session_match(session_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return _match_out(db, get_session_for(db, user, session_id))


class Resolve(BaseModel):
    decision: Literal["link", "new"]
    patient_id: str | None = None


@router.post("/sessions/{session_id}/patient-match")
def resolve_match(session_id: str, body: Resolve, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    service.can_resolve(user, s)
    p = service.resolve(db, s, user, body.decision, body.patient_id)
    detail = {"session_id": s.id, "decision": body.decision}
    r = reports.latest(db, s.id)
    if r is not None and r.status == ReportStatus.approved:
        detail["profile"] = sync.from_report(db, s, r, user.id)
        detail["flags"] = len(monitor.evaluate(db, p.id))
    audit.record(db, request, user, "edit", "patient_match", s.patient_match.id if s.patient_match else None, detail)
    db.commit()
    db.refresh(s)
    return _match_out(db, s)
