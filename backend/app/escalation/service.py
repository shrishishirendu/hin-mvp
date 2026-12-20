"""Alerts (ESC-01..03): raised from monitoring flags and red-flag readings, routed by an approved pathway, escalated when
nobody acknowledges in time, and closed only by a person recording an outcome."""
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from ..models import Alert, AlertEvent, AlertPathway, Deviation, MonitorRule, Observation, Patient, RecordingSession, Role, User, utcnow
from ..monitoring.quality import aware
from ..profile import readings as codes
from ..profile import service as profile
from . import emergency

OUTCOMES = {
    "contacted_patient": "Contacted the patient",
    "arranged_review": "Arranged a review or appointment",
    "changed_treatment": "Changed treatment",
    "sent_to_emergency": "Sent to emergency care",
    "no_action_needed": "Looked at; no action needed",
    "false_alarm": "False alarm (rule or data problem)",
}


def treating_clinician(db: Session, patient: Patient) -> User | None:
    """The clinician who registered the patient, else the clinician on their latest session."""
    u = db.get(User, patient.created_by_id) if patient.created_by_id else None
    if u and u.is_active and u.role == Role.clinician:
        return u
    s = db.scalar(select(RecordingSession).where(RecordingSession.patient_id == patient.id).order_by(desc(RecordingSession.created_at)))
    u = db.get(User, s.created_by_id) if s else None
    return u if u and u.is_active and u.role == Role.clinician else None


def pathway_for(db: Session, urgency: str) -> AlertPathway | None:
    return db.scalar(select(AlertPathway).where(AlertPathway.status == "approved", AlertPathway.urgency == urgency)
                     .order_by(desc(AlertPathway.decided_at)))


def _route(db: Session, a: Alert, now: datetime) -> None:
    patient = db.get(Patient, a.patient_id)
    pw = pathway_for(db, a.urgency)
    a.pathway_id = pw.id if pw else None
    if pw is None:
        a.assigned_to_id, a.ack_due_at = None, None
        a.routing_note = f"No approved {a.urgency} pathway: waiting in the clinical reviewers' queue"
    else:
        first = treating_clinician(db, patient) if pw.first == "treating_clinician" else db.get(User, pw.first_user_id)
        if first is None or not first.is_active:
            first = db.get(User, pw.escalate_to_id)
            a.level, a.routing_note = 2, f"{pw.name}: no first recipient could be found, so sent straight to the escalation contact"
        else:
            a.routing_note = f"{pw.name}: {'treating clinician' if pw.first == 'treating_clinician' else 'named recipient'} first, " \
                             f"escalates after {pw.ack_minutes} min without acknowledgement"
        a.assigned_to_id, a.ack_due_at = first.id, now + timedelta(minutes=pw.ack_minutes)
    db.add(AlertEvent(alert_id=a.id, kind="routed", to_id=a.assigned_to_id, note=a.routing_note, at=now))


def _evidence(rs: list[Observation]) -> list[dict]:
    return [{"id": r.id, "at": aware(r.observed_at).isoformat(), "value": codes.fmt(r.code, r.value, r.value2), "unit": codes.CODES[r.code]["unit"],
             "source": codes.label(r.source, r.verified_by_id is not None), "device": r.device} for r in rs]


def on_deviations(db: Session, created: list[Deviation], cleared: list[Deviation], now: datetime | None = None) -> list[Alert]:
    now = now or utcnow()
    out = []
    for d in created:
        rule = db.get(MonitorRule, d.rule_id)
        rs = sorted(db.scalars(select(Observation).where(Observation.id.in_(d.evidence_ids))).all(), key=lambda r: aware(r.observed_at))
        a = Alert(patient_id=d.patient_id, deviation_id=d.id, rule_id=rule.id, kind="deviation", urgency=rule.urgency or "routine",
                  title=f"{rule.name}", what_changed=d.summary, evidence=_evidence(rs), baseline=d.baseline, limits=list(d.limits),
                  first_at=d.first_at, last_at=d.last_at, status="open", level=1, routing_note="", created_at=now)
        db.add(a)
        db.flush()
        db.add(AlertEvent(alert_id=a.id, kind="raised", note=f"Raised by approved rule “{rule.name}”", at=now))
        _route(db, a, now)
        out.append(a)
    for d in cleared:
        a = db.scalar(select(Alert).where(Alert.deviation_id == d.id))
        if a and a.flag_cleared_at is None:
            a.flag_cleared_at = now
            db.add(AlertEvent(alert_id=a.id, kind="flag_cleared", note="Later readings no longer meet the rule. The alert stays open until someone records an outcome.", at=now))
    db.flush()
    return out


def on_reading(db: Session, o: Observation, now: datetime | None = None) -> tuple[Alert | None, dict | None]:
    """A reading in the emergency range raises an urgent alert at once, whatever the rules say, and returns the fixed
    emergency guidance to show. Readings a clinician took in person are not alerted: the clinician is already there."""
    reason = emergency.check(o.code, o.value, o.value2)
    if not reason:
        return None, None
    if o.source == "clinician_verified":
        return None, emergency.GUIDANCE
    now = now or utcnow()
    at = aware(o.observed_at)
    a = Alert(patient_id=o.patient_id, observation_id=o.id, kind="red_flag", urgency="urgent", title=f"{codes.CODES[o.code]['label']} in the emergency range",
              what_changed=f"{reason}: {codes.fmt(o.code, o.value, o.value2)} {codes.CODES[o.code]['unit']} on {at:%d %b %H:%M} UTC",
              evidence=_evidence([o]), baseline=None,
              limits=[f"One {codes.label(o.source, False).lower()} reading; not yet checked by a clinician",
                      f"Emergency thresholds are fixed ({emergency.GUIDANCE_VERSION}), not set per patient"],
              first_at=at, last_at=at, emergency_guidance=True, status="open", level=1, routing_note="", created_at=now)
    db.add(a)
    db.flush()
    db.add(AlertEvent(alert_id=a.id, kind="raised", note=f"Red-flag limit met: {reason}. Fixed emergency guidance was shown.", at=now))
    _route(db, a, now)
    db.flush()
    return a, emergency.GUIDANCE


def sweep(db: Session, now: datetime | None = None) -> int:
    """Escalate first-level alerts nobody acknowledged in time. Runs in the background worker and before alert lists."""
    now = now or utcnow()
    n = 0
    for a in db.scalars(select(Alert).where(Alert.status == "open", Alert.level == 1, Alert.ack_due_at.is_not(None))).all():
        if aware(a.ack_due_at) > now:
            continue
        pw = db.get(AlertPathway, a.pathway_id)
        to = db.get(User, pw.escalate_to_id)
        prev = a.assigned_to_id
        a.level, a.assigned_to_id, a.escalated_at = 2, to.id, now
        a.ack_due_at = now + timedelta(minutes=pw.ack_minutes)
        db.add(AlertEvent(alert_id=a.id, kind="escalated", to_id=to.id,
                          note=f"Not acknowledged within {pw.ack_minutes} min" + (" by the first recipient" if prev else ""), at=now))
        n += 1
    db.flush()
    return n


def recipients(db: Session, a: Alert) -> set[str]:
    ids = {e.to_id for e in db.scalars(select(AlertEvent).where(AlertEvent.alert_id == a.id)) if e.to_id}
    return ids | ({a.assigned_to_id} if a.assigned_to_id else set())


def visible_alerts_query(db: Session, user: User):
    """An alert is seen by everyone it was routed to, by clinicians and reviewers who can see the patient, and (while
    unrouted) by every clinical reviewer. Admins see only counts."""
    if user.role == Role.admin:
        return select(Alert).where(False)
    routed = select(AlertEvent.alert_id).where(AlertEvent.to_id == user.id)
    patients = profile.visible_patients_query(user).with_only_columns(Patient.id)
    cond = or_(Alert.assigned_to_id == user.id, Alert.id.in_(routed), Alert.patient_id.in_(patients))
    if user.role == Role.reviewer:
        cond = or_(cond, Alert.assigned_to_id.is_(None))
    return select(Alert).where(cond)


def get_alert_for(db: Session, user: User, alert_id: str) -> Alert:
    a = db.scalar(visible_alerts_query(db, user).where(Alert.id == alert_id))
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    return a
