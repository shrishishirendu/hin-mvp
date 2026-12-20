"""Alerts and escalation (ESC-01..04): the alert inbox, acknowledgement and outcome, routing pathways, response
statistics for tuning rules, and the fixed emergency guidance."""
from statistics import median
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..escalation import emergency
from ..escalation import service as svc
from ..models import Alert, AlertEvent, AlertPathway, Deviation, MonitorRule, Patient, Role, User, utcnow
from ..monitoring.quality import aware
from ..security import current_user, require_roles

router = APIRouter(prefix="/api", tags=["alerts"])
staff = require_roles(Role.clinician, Role.reviewer)


def _names(db: Session, ids) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _brief(a: Alert, names: dict, patients: dict, now) -> dict:
    p = patients.get(a.patient_id)
    overdue = a.status == "open" and a.ack_due_at is not None and aware(a.ack_due_at) <= now
    return {"id": a.id, "kind": a.kind, "urgency": a.urgency, "title": a.title, "what_changed": a.what_changed, "status": a.status,
            "level": a.level, "assigned_to": names.get(a.assigned_to_id or ""), "assigned_to_id": a.assigned_to_id,
            "ack_due_at": a.ack_due_at, "overdue": overdue, "created_at": a.created_at, "first_at": a.first_at, "last_at": a.last_at,
            "flag_cleared": a.flag_cleared_at is not None, "emergency_guidance": a.emergency_guidance, "outcome": a.outcome,
            "patient": {"id": p.id, "name": f"{p.given_name} {p.family_name}", "mrn": p.mrn} if p else None}


@router.get("/emergency-guidance")
def guidance():
    """Public: the fixed emergency guidance (ESC-04). No login, no data."""
    return emergency.GUIDANCE


@router.get("/alerts")
def list_alerts(scope: Literal["mine", "all"] = "mine", state: Literal["active", "closed", "any"] = "active",
                db: Session = Depends(get_db), user: User = Depends(staff)):
    if svc.sweep(db):
        db.commit()
    q = svc.visible_alerts_query(db, user)
    if scope == "mine":
        q = q.where(Alert.assigned_to_id == user.id) if user.role == Role.clinician else \
            q.where((Alert.assigned_to_id == user.id) | Alert.assigned_to_id.is_(None))
    if state == "active":
        q = q.where(Alert.status != "closed")
    elif state == "closed":
        q = q.where(Alert.status == "closed")
    rows = db.scalars(q.order_by(desc(Alert.created_at)).limit(300)).all()
    names = _names(db, {a.assigned_to_id for a in rows})
    patients = {p.id: p for p in db.scalars(select(Patient).where(Patient.id.in_({a.patient_id for a in rows})))} if rows else {}
    now = utcnow()
    out = [_brief(a, names, patients, now) for a in rows]
    out.sort(key=lambda x: (x["status"] == "closed", x["urgency"] != "urgent", not x["overdue"], -x["created_at"].timestamp()))
    return out


@router.get("/alerts/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if user.role == Role.admin:
        return {"mine_open": 0, "urgent": 0, "overdue": 0}
    if svc.sweep(db):
        db.commit()
    q = svc.visible_alerts_query(db, user).where(Alert.status == "open")
    mine = [a for a in db.scalars(q) if a.assigned_to_id == user.id or (user.role == Role.reviewer and a.assigned_to_id is None)]
    now = utcnow()
    return {"mine_open": len(mine), "urgent": sum(a.urgency == "urgent" for a in mine),
            "overdue": sum(a.ack_due_at is not None and aware(a.ack_due_at) <= now for a in mine)}


@router.get("/alerts/{alert_id}")
def get_alert(alert_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(staff)):
    if svc.sweep(db):
        db.commit()
    a = svc.get_alert_for(db, user, alert_id)
    events = db.scalars(select(AlertEvent).where(AlertEvent.alert_id == a.id).order_by(AlertEvent.at)).all()
    pw = db.get(AlertPathway, a.pathway_id) if a.pathway_id else None
    rule = db.get(MonitorRule, a.rule_id) if a.rule_id else None
    dev = db.get(Deviation, a.deviation_id) if a.deviation_id else None
    names = _names(db, {a.assigned_to_id, a.acknowledged_by_id, a.closed_by_id} | {e.by_id for e in events} | {e.to_id for e in events})
    p = db.get(Patient, a.patient_id)
    audit.record(db, request, user, "view", "alert", a.id)
    db.commit()
    from ..monitoring import rules as rules_mod
    return {**_brief(a, names, {p.id: p}, utcnow()),
            "evidence": a.evidence, "baseline": a.baseline, "limits": a.limits, "routing_note": a.routing_note,
            "escalated_at": a.escalated_at, "acknowledged_by": names.get(a.acknowledged_by_id or ""), "acknowledged_at": a.acknowledged_at,
            "outcome_label": svc.OUTCOMES.get(a.outcome or ""), "outcome_note": a.outcome_note, "closed_by": names.get(a.closed_by_id or ""),
            "closed_at": a.closed_at, "flag_cleared_at": a.flag_cleared_at, "flag_status": dev.status if dev else None,
            "rule": {"id": rule.id, "name": rule.name, "description": rules_mod.describe(rule), "rationale": rule.rationale} if rule else None,
            "pathway": {"id": pw.id, "name": pw.name, "ack_minutes": pw.ack_minutes, "escalate_to": names.get(pw.escalate_to_id) or
                        _names(db, {pw.escalate_to_id}).get(pw.escalate_to_id)} if pw else None,
            "guidance": emergency.GUIDANCE if a.emergency_guidance else None,
            "outcomes": svc.OUTCOMES,
            "events": [{"kind": e.kind, "at": e.at, "by": names.get(e.by_id or ""), "to": names.get(e.to_id or ""), "note": e.note} for e in events],
            "can_act": a.status != "closed"}


class Ack(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: str, body: Ack, request: Request, db: Session = Depends(get_db), user: User = Depends(staff)):
    a = svc.get_alert_for(db, user, alert_id)
    if a.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This alert is already {a.status}")
    now = utcnow()
    a.status, a.acknowledged_by_id, a.acknowledged_at = "acknowledged", user.id, now
    if a.assigned_to_id != user.id:
        a.assigned_to_id = user.id
    db.add(AlertEvent(alert_id=a.id, kind="acknowledged", by_id=user.id, note=(body.note or "").strip() or None, at=now))
    audit.record(db, request, user, "edit", "alert", a.id, {"state": "acknowledged", "minutes": round((now - aware(a.created_at)).total_seconds() / 60, 1)})
    db.commit()
    return {"id": a.id, "status": a.status}


class Close(BaseModel):
    outcome: str
    note: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def known(self):
        if self.outcome not in svc.OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(svc.OUTCOMES)}")
        return self


@router.post("/alerts/{alert_id}/close")
def close(alert_id: str, body: Close, request: Request, db: Session = Depends(get_db), user: User = Depends(staff)):
    a = svc.get_alert_for(db, user, alert_id)
    if a.status == "closed":
        raise HTTPException(status.HTTP_409_CONFLICT, "This alert is already closed")
    now = utcnow()
    if a.status == "open":  # closing implies it was seen
        a.acknowledged_by_id, a.acknowledged_at = user.id, now
        db.add(AlertEvent(alert_id=a.id, kind="acknowledged", by_id=user.id, at=now))
    a.status, a.outcome, a.outcome_note, a.closed_by_id, a.closed_at = "closed", body.outcome, body.note.strip(), user.id, now
    db.add(AlertEvent(alert_id=a.id, kind="closed", by_id=user.id, note=f"{svc.OUTCOMES[body.outcome]}: {body.note.strip()}", at=now))
    audit.record(db, request, user, "edit", "alert", a.id, {"state": "closed", "outcome": body.outcome})
    db.commit()
    return {"id": a.id, "status": a.status}


# ---- statistics for tuning rules and pathways (ESC-03): counts and times only, no patient content ---------------------

@router.get("/alert-stats")
def stats(db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin, Role.reviewer, Role.clinician))):
    rows = db.scalars(select(Alert)).all()
    out: dict[str, dict] = {}
    for a in rows:
        key = a.rule_id or "red_flag"
        s = out.setdefault(key, {"alerts": 0, "closed": 0, "escalated": 0, "outcomes": {}, "_ack": []})
        s["alerts"] += 1
        s["escalated"] += a.escalated_at is not None
        if a.acknowledged_at:
            s["_ack"].append((aware(a.acknowledged_at) - aware(a.created_at)).total_seconds() / 60)
        if a.status == "closed":
            s["closed"] += 1
            s["outcomes"][a.outcome] = s["outcomes"].get(a.outcome, 0) + 1
    names = {r.id: r.name for r in db.scalars(select(MonitorRule).where(MonitorRule.id.in_(set(out) - {"red_flag"})))} if out else {}
    result = []
    for k, s in out.items():
        ack = s.pop("_ack")
        result.append({**s, "rule_id": None if k == "red_flag" else k, "name": "Emergency-range readings" if k == "red_flag" else names.get(k, "?"),
                       "median_ack_minutes": round(median(ack), 1) if ack else None,
                       "false_alarm_rate": round(s["outcomes"].get("false_alarm", 0) / s["closed"], 2) if s["closed"] else None})
    return {"by_rule": sorted(result, key=lambda r: -r["alerts"]), "outcomes": svc.OUTCOMES}


# ---- pathways (ESC-02) -----------------------------------------------------------------------------------------------

def pw_out(p: AlertPathway, names: dict) -> dict:
    return {"id": p.id, "name": p.name, "urgency": p.urgency, "first": p.first, "first_user": names.get(p.first_user_id or ""),
            "first_user_id": p.first_user_id, "ack_minutes": p.ack_minutes, "escalate_to": names.get(p.escalate_to_id),
            "escalate_to_id": p.escalate_to_id, "rationale": p.rationale, "status": p.status, "created_by": names.get(p.created_by_id),
            "created_at": p.created_at, "decided_by": names.get(p.decided_by_id or ""), "decided_at": p.decided_at,
            "decision_note": p.decision_note, "retired_at": p.retired_at}


def _pw_names(db, ps):
    return _names(db, {x for p in ps for x in (p.first_user_id, p.escalate_to_id, p.created_by_id, p.decided_by_id)})


@router.get("/alert-pathways")
def list_pathways(db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin, Role.reviewer, Role.clinician))):
    ps = db.scalars(select(AlertPathway).order_by(desc(AlertPathway.created_at))).all()
    return [pw_out(p, _pw_names(db, ps)) for p in ps]


@router.get("/alert-pathways/people")
def people(db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin, Role.reviewer))):
    """Who can receive alerts: active clinicians and reviewers (names and roles only)."""
    us = db.scalars(select(User).where(User.is_active.is_(True), User.role.in_([Role.clinician, Role.reviewer])).order_by(User.full_name)).all()
    return [{"id": u.id, "name": u.full_name, "role": u.role.value} for u in us]


class PathwayIn(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    urgency: Literal["routine", "urgent"]
    first: Literal["treating_clinician", "user"] = "treating_clinician"
    first_user_id: str | None = None
    ack_minutes: int = Field(ge=1, le=7 * 24 * 60)
    escalate_to_id: str
    rationale: str = Field(min_length=10, max_length=500)


@router.post("/alert-pathways", status_code=201)
def create_pathway(body: PathwayIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin))):
    ids = [body.escalate_to_id] + ([body.first_user_id] if body.first == "user" else [])
    if body.first == "user" and not body.first_user_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose the first recipient")
    for uid in ids:
        u = db.get(User, uid or "")
        if u is None or not u.is_active or u.role == Role.admin:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Recipients must be active clinicians or reviewers")
    if body.urgency == "urgent" and body.ack_minutes > 60:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Urgent alerts must escalate within 60 minutes")
    p = AlertPathway(**{**body.model_dump(), "first_user_id": body.first_user_id if body.first == "user" else None}, status="draft", created_by_id=user.id)
    db.add(p)
    db.flush()
    audit.record(db, request, user, "create", "alert_pathway", p.id, {"urgency": p.urgency})
    db.commit()
    return pw_out(p, _pw_names(db, [p]))


class Decide(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=300)


@router.post("/alert-pathways/{pid}/decide")
def decide_pathway(pid: str, body: Decide, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.reviewer))):
    p = db.get(AlertPathway, pid)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such pathway")
    if p.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This pathway is already {p.status}")
    if body.decision == "reject" and not (body.note or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say why the pathway is rejected")
    now = utcnow()
    if body.decision == "approve":
        for old in db.scalars(select(AlertPathway).where(AlertPathway.status == "approved", AlertPathway.urgency == p.urgency)):
            old.status, old.retired_at, old.decision_note = "retired", now, f"Replaced by “{p.name}”"
    p.status = "approved" if body.decision == "approve" else "rejected"
    p.decided_by_id, p.decided_at, p.decision_note = user.id, now, (body.note or "").strip() or None
    db.flush()
    rerouted = 0
    if p.status == "approved":  # alerts waiting without a pathway are routed now
        for a in db.scalars(select(Alert).where(Alert.status == "open", Alert.pathway_id.is_(None), Alert.urgency == p.urgency)):
            svc._route(db, a, now)
            rerouted += 1
    audit.record(db, request, user, "approve" if p.status == "approved" else "edit", "alert_pathway", p.id,
                 {"decision": body.decision, "routed": rerouted})
    db.commit()
    return {**pw_out(p, _pw_names(db, [p])), "routed": rerouted}


class Retire(BaseModel):
    note: str = Field(min_length=3, max_length=300)


@router.post("/alert-pathways/{pid}/retire")
def retire_pathway(pid: str, body: Retire, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin, Role.reviewer))):
    p = db.get(AlertPathway, pid)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such pathway")
    if p.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an approved pathway is retired")
    p.status, p.retired_at, p.decision_note = "retired", utcnow(), body.note.strip()
    audit.record(db, request, user, "edit", "alert_pathway", p.id, {"state": "retired"})
    db.commit()
    return pw_out(p, _pw_names(db, [p]))
