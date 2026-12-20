"""Deviation rules (MON-03): only approved rules run, only over clean readings, and every flag carries its evidence,
the baseline used and its limits."""
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Deviation, MonitorRule, Observation, utcnow
from ..profile import readings as codes
from . import baseline, quality
from .quality import aware


def describe(rule: MonitorRule) -> str:
    c = codes.CODES[rule.code]
    what = f"{c['label']}{f' ({rule.part})' if rule.part else ''}"
    unit = "%" if rule.amount_unit == "percent" else f" {c['unit']}"
    cond = {"above": f"at or above {rule.amount:g}{unit}", "below": f"at or below {rule.amount:g}{unit}",
            "rise": f"{rule.amount:g}{unit} or more above the patient's baseline",
            "fall": f"{rule.amount:g}{unit} or more below the patient's baseline"}[rule.kind]
    n = "the latest reading" if rule.consecutive == 1 else f"{rule.consecutive} readings in a row"
    return f"{what} {cond} on {n} within {rule.within_days} days"


def clean_series(db: Session, patient_id: str, code: str) -> tuple[list[Observation], dict[str, list[str]], list[Observation]]:
    rs = db.scalars(select(Observation).where(Observation.patient_id == patient_id, Observation.code == code)).all()
    issues = quality.issues_for(rs)
    clean = sorted([r for r in rs if r.id not in issues], key=lambda r: aware(r.observed_at))
    return clean, issues, rs


def meets(rule: MonitorRule, r: Observation, base: dict | None) -> bool:
    part = rule.part or "value"
    v = baseline.get(r, part if rule.code == "bp" else "value")
    if v is None:
        return False
    if rule.kind == "above":
        return v >= rule.amount
    if rule.kind == "below":
        return v <= rule.amount
    if not base:
        return False
    b = base[part if rule.code == "bp" else "value"]
    diff = v - b if rule.kind == "rise" else b - v
    return (100 * diff / b if b else 0) >= rule.amount if rule.amount_unit == "percent" else diff >= rule.amount


def evaluate(db: Session, patient_id: str, now: datetime | None = None) -> list[Deviation]:
    """Bring the patient's open deviations in line with the approved rules and current readings. Returns new flags."""
    now = now or utcnow()
    rules = db.scalars(select(MonitorRule).where(MonitorRule.status == "approved",
                                                 or_(MonitorRule.patient_id.is_(None), MonitorRule.patient_id == patient_id))).all()
    created, cleared = [], []
    series: dict[str, tuple] = {}
    for rule in rules:
        if rule.code not in series:
            clean, issues, all_rs = clean_series(db, patient_id, rule.code)
            series[rule.code] = (clean, issues, all_rs, baseline.summarise(rule.code, clean, now))
        clean, issues, all_rs, summ = series[rule.code]
        base = summ["baseline"]
        last = clean[-rule.consecutive:] if len(clean) >= rule.consecutive else []
        fired = bool(last) and all(meets(rule, r, base) for r in last) and \
            aware(last[-1].observed_at) - aware(last[0].observed_at) <= timedelta(days=rule.within_days) and \
            now - aware(last[-1].observed_at) <= timedelta(days=rule.within_days)
        open_dev = db.scalar(select(Deviation).where(Deviation.patient_id == patient_id, Deviation.rule_id == rule.id, Deviation.status == "open"))
        if fired:
            ids = [r.id for r in last]
            if open_dev and set(open_dev.evidence_ids) == set(ids):
                continue
            if open_dev:  # same rule, newer evidence: update the open flag rather than raise another
                open_dev.evidence_ids, open_dev.last_at = ids, aware(last[-1].observed_at)
                continue
            vals = ", ".join(codes.fmt(r.code, r.value, r.value2) for r in last)
            labels = sorted({codes.label(r.source, r.verified_by_id is not None) for r in last})
            limits = [f"Readings used: {', '.join(labels)}"]
            excluded = [r for r in all_rs if r.id in issues and aware(r.observed_at) >= aware(last[0].observed_at)]
            if excluded:
                limits.append(f"{len(excluded)} reading(s) in this period left out for data quality")
            if rule.kind in ("rise", "fall") and base:
                limits.append(f"Baseline from {base['n']} readings")
            if not base and rule.kind in ("above", "below"):
                limits.append("No baseline yet for this patient")
            d = Deviation(patient_id=patient_id, rule_id=rule.id, code=rule.code, status="open",
                          summary=f"{describe(rule)}: {vals} {codes.CODES[rule.code]['unit']}", evidence_ids=ids,
                          baseline={k: v for k, v in (base or {}).items() if k not in ("start", "end")} or None, limits=limits,
                          first_at=aware(last[0].observed_at), last_at=aware(last[-1].observed_at))
            db.add(d)
            created.append(d)
        elif open_dev:
            open_dev.status, open_dev.cleared_at = "cleared", now
            cleared.append(open_dev)
    db.flush()
    from ..escalation import service as alerts  # alerts depend on monitoring, not the other way round
    alerts.on_deviations(db, created, cleared, now)
    return created


def evaluate_rule_everywhere(db: Session, rule: MonitorRule) -> int:
    pids = [rule.patient_id] if rule.patient_id else list(set(db.scalars(select(Observation.patient_id).where(Observation.code == rule.code))))
    return sum(len(evaluate(db, pid)) for pid in pids)
