"""Monitoring (MON-01..04): reading import, baseline and trend per measure, data quality, deviation rules and flags."""
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Alert, Deviation, MonitorRule, Observation, Role, User, utcnow
from ..escalation import service as alerts
from ..monitoring import baseline, importer, quality, rules
from ..monitoring.quality import aware
from ..profile import readings as codes
from ..profile import service as profile
from ..security import current_user, require_roles

router = APIRouter(prefix="/api", tags=["monitoring"])


def _names(db: Session, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def rule_out(r: MonitorRule, names: dict) -> dict:
    return {"id": r.id, "name": r.name, "code": r.code, "part": r.part, "kind": r.kind, "amount": r.amount, "amount_unit": r.amount_unit,
            "consecutive": r.consecutive, "within_days": r.within_days, "patient_id": r.patient_id, "rationale": r.rationale,
            "status": r.status, "description": rules.describe(r), "created_by": names.get(r.created_by_id), "created_at": r.created_at,
            "decided_by": names.get(r.decided_by_id or ""), "decided_at": r.decided_at, "decision_note": r.decision_note,
            "retired_at": r.retired_at, "urgency": r.urgency or "routine"}


def dev_out(d: Deviation, rule: MonitorRule | None, alert: dict | None = None) -> dict:
    return {"alert": alert, "id": d.id, "code": d.code, "status": d.status, "summary": d.summary, "evidence_ids": d.evidence_ids, "baseline": d.baseline,
            "limits": d.limits, "first_at": d.first_at, "last_at": d.last_at, "created_at": d.created_at, "cleared_at": d.cleared_at,
            "rule": {"id": rule.id, "name": rule.name, "description": rules.describe(rule), "status": rule.status} if rule else None}


# ---- per-patient monitoring view (MON-02, MON-04) --------------------------------------------------------------------

@router.get("/patients/{patient_id}/monitoring")
def monitoring(patient_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    p = profile.get_patient_for(db, user, patient_id)
    now = utcnow()
    obs = db.scalars(select(Observation).where(Observation.patient_id == p.id)).all()
    measures = []
    for code in [c for c in codes.CODES if any(o.code == c for o in obs)]:
        rs = sorted([o for o in obs if o.code == code], key=lambda o: aware(o.observed_at))
        issues = quality.issues_for(rs)
        clean = [r for r in rs if r.id not in issues]
        gap = quality.gap_issue(rs, now)
        measures.append({
            "code": code, "label": codes.CODES[code]["label"], "unit": codes.CODES[code]["unit"], "parts": baseline.parts(code),
            "points": [{"id": r.id, "at": aware(r.observed_at), "value": r.value, "value2": r.value2,
                        "source": r.source, "source_label": codes.label(r.source, r.verified_by_id is not None),
                        "issues": issues.get(r.id, [])} for r in rs],
            **baseline.summarise(code, clean, now),
            "quality": {"excluded": len(issues), "gap": gap},
        })
    devs = db.scalars(select(Deviation).where(Deviation.patient_id == p.id).order_by(Deviation.created_at.desc())).all()
    rule_map = {r.id: r for r in db.scalars(select(MonitorRule).where(MonitorRule.id.in_({d.rule_id for d in devs})))} if devs else {}
    al = db.scalars(select(Alert).where(Alert.patient_id == p.id)).all()
    names = _names(db, {a.assigned_to_id for a in al})
    brief = lambda a: {"id": a.id, "status": a.status, "urgency": a.urgency, "assigned_to": names.get(a.assigned_to_id or ""),  # noqa: E731
                       "level": a.level, "outcome": a.outcome, "title": a.title, "kind": a.kind, "created_at": a.created_at,
                       "what_changed": a.what_changed}
    by_dev = {a.deviation_id: brief(a) for a in al if a.deviation_id}
    audit.record(db, request, user, "view", "monitoring", p.id)
    db.commit()
    return {"patient_id": p.id, "measures": measures, "deviations": [dev_out(d, rule_map.get(d.rule_id), by_dev.get(d.id)) for d in devs],
            "red_flag_alerts": [brief(a) for a in sorted(al, key=lambda a: a.created_at, reverse=True) if a.kind == "red_flag"],
            "windows": {"recent_days": baseline.RECENT.days, "baseline_days": [baseline.RECENT.days + 1, baseline.BASELINE_FROM.days]}}


# ---- import (MON-01) -------------------------------------------------------------------------------------------------

class ImportIn(BaseModel):
    content: str = Field(min_length=1, max_length=500_000)
    source: Literal["device", "imported", "patient_reported"]
    device: str | None = Field(default=None, max_length=120)
    dry_run: bool = True


@router.post("/patients/{patient_id}/readings/import")
def import_readings(patient_id: str, body: ImportIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician))):
    p = profile.get_patient_for(db, user, patient_id)
    if body.source == "device" and not (body.device or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Name the device the file came from")
    try:
        rows = importer.parse(body.content, utcnow())
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    existing = db.scalars(select(Observation).where(Observation.patient_id == p.id)).all()
    for r in [r for r in rows if r["ok"]]:
        if any(o.code == r["code"] and o.value == r["value"] and o.value2 == r["value2"]
               and abs(aware(o.observed_at) - r["observed_at"]) <= timedelta(minutes=1) for o in existing):
            r.update(ok=False, error="Already recorded", duplicate=True)
    accepted = [r for r in rows if r["ok"]]
    new_flags = []
    red = []
    if not body.dry_run and accepted:
        for r in accepted:
            o = Observation(patient_id=p.id, code=r["code"], value=r["value"], value2=r["value2"], unit=codes.CODES[r["code"]]["unit"],
                               unit_assumed=r["unit_assumed"], observed_at=r["observed_at"], source=body.source,
                               device=(body.device or "").strip() or None, note="Imported from file", entered_by_id=user.id)
            db.add(o)
            db.flush()
            a, _ = alerts.on_reading(db, o)
            if a:
                red.append(a)
        new_flags = rules.evaluate(db, p.id)
        audit.record(db, request, user, "create", "reading_import", p.id,
                     {"accepted": len(accepted), "rejected": len(rows) - len(accepted), "source": body.source, "flags": len(new_flags),
                      "red_flags": len(red)})
        db.commit()
    for r in rows:
        if "observed_at" in r:
            r["observed_at"] = r["observed_at"].isoformat()
    return {"dry_run": body.dry_run, "accepted": len(accepted), "rejected": len(rows) - len(accepted), "rows": rows, "new_flags": len(new_flags),
            "red_flags": len(red), "emergency": alerts.emergency.GUIDANCE if red else None,
            "red_flag_rows": [r["row"] for r in rows if r["ok"] and alerts.emergency.check(r["code"], r["value"], r["value2"])]}


# ---- rules (MON-03) --------------------------------------------------------------------------------------------------

class RuleIn(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    code: str
    part: Literal["systolic", "diastolic"] | None = None
    kind: Literal["above", "below", "rise", "fall"]
    amount: float = Field(gt=0)
    amount_unit: Literal["value", "percent"] = "value"
    consecutive: int = Field(default=1, ge=1, le=20)
    within_days: int = Field(default=14, ge=1, le=90)
    patient_id: str | None = None
    rationale: str = Field(min_length=10, max_length=500)
    urgency: Literal["routine", "urgent"] = "routine"

    @model_validator(mode="after")
    def coherent(self):
        if self.code not in codes.CODES:
            raise ValueError(f"code must be one of {sorted(codes.CODES)}")
        if (self.code == "bp") != (self.part is not None):
            raise ValueError("Blood pressure rules name systolic or diastolic; other measures do not")
        if self.amount_unit == "percent" and self.kind in ("above", "below"):
            raise ValueError("Fixed limits are in the measure's unit; percent is for change from baseline")
        if self.kind in ("above", "below") and self.amount_unit == "value":
            lo, hi = codes.CODES[self.code]["range"]
            if not lo <= self.amount <= hi:
                raise ValueError("That limit is outside the possible range for this measure")
        return self


@router.get("/monitor-rules")
def list_rules(db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician, Role.reviewer))):
    rs = db.scalars(select(MonitorRule).order_by(MonitorRule.created_at.desc())).all()
    names = _names(db, {r.created_by_id for r in rs} | {r.decided_by_id for r in rs})
    visible = {p.id for p in db.scalars(profile.visible_patients_query(user))}
    return [rule_out(r, names) for r in rs if r.patient_id is None or r.patient_id in visible]


@router.post("/monitor-rules", status_code=201)
def create_rule(body: RuleIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician))):
    if body.patient_id:
        profile.get_patient_for(db, user, body.patient_id)
    r = MonitorRule(**body.model_dump(), status="draft", created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.record(db, request, user, "create", "monitor_rule", r.id, {"code": r.code, "kind": r.kind})
    db.commit()
    return rule_out(r, _names(db, {user.id}))


class Decide(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=300)


@router.post("/monitor-rules/{rule_id}/decide")
def decide_rule(rule_id: str, body: Decide, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.reviewer))):
    r = db.get(MonitorRule, rule_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such rule")
    if r.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This rule is already {r.status}")
    if r.created_by_id == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "A rule is approved by someone other than its author")
    if body.decision == "reject" and not (body.note or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say why the rule is rejected")
    r.status = "approved" if body.decision == "approve" else "rejected"
    r.decided_by_id, r.decided_at, r.decision_note = user.id, utcnow(), (body.note or "").strip() or None
    db.flush()
    flags = rules.evaluate_rule_everywhere(db, r) if r.status == "approved" else 0
    audit.record(db, request, user, "approve" if r.status == "approved" else "edit", "monitor_rule", r.id,
                 {"decision": body.decision, "flags_raised": flags})
    db.commit()
    return {**rule_out(r, _names(db, {r.created_by_id, user.id})), "flags_raised": flags}


class Retire(BaseModel):
    note: str = Field(min_length=3, max_length=300)


@router.post("/monitor-rules/{rule_id}/retire")
def retire_rule(rule_id: str, body: Retire, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician, Role.reviewer))):
    r = db.get(MonitorRule, rule_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such rule")
    if r.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an approved rule is retired")
    r.status, r.retired_by_id, r.retired_at, r.decision_note = "retired", user.id, utcnow(), body.note.strip()
    closed = []
    for d in db.scalars(select(Deviation).where(Deviation.rule_id == r.id, Deviation.status == "open")):
        d.status, d.cleared_at = "cleared", utcnow()
        d.limits = [*d.limits, "Cleared because its rule was retired"]
        closed.append(d)
    alerts.on_deviations(db, [], closed)
    closed = len(closed)
    audit.record(db, request, user, "edit", "monitor_rule", r.id, {"state": "retired", "flags_closed": closed})
    db.commit()
    return rule_out(r, _names(db, {r.created_by_id, r.decided_by_id}))
