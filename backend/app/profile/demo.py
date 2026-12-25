"""A synthetic demo patient for staging (never production): a few weeks of home readings and a medicine list,
so the profile and timeline have history before the sample consult is linked to it."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AlertPathway, MonitorRule, Observation, Patient, PatientFact, User
from . import sync

DEMO_MRN = "SYN-100001"


def seed(db: Session) -> None:
    seed_rule(db)
    seed_pathways(db)
    if db.scalar(select(Patient.id).where(Patient.mrn == DEMO_MRN)):
        return
    clin = db.scalar(select(User).where(User.email == "clinician@hin.test"))
    if clin is None:
        return
    p = Patient(mrn=DEMO_MRN, given_name="Theo", family_name="Marsh", date_of_birth=date(1961, 3, 14), sex="Male", created_by_id=clin.id)
    db.add(p)
    db.flush()
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(days=30)
    f = PatientFact(patient_id=p.id, kind="medicine", key="amlodipine", name="amlodipine", status="active")
    db.add(f)
    db.flush()
    sync.record_change(db, f, {"name": "amlodipine", "dose": "5 mg", "frequency": "once daily", "status": "active"},
                       provenance="clinician_entered", at=start, by_id=clin.id, note="From the previous GP summary (synthetic)")
    home = [(146, 92), (149, 94), (144, 90), (151, 95), (147, 91), (150, 93), (145, 90), (152, 96), (148, 92), (149, 93)]
    for i, (sys_, dia) in enumerate(home):
        db.add(Observation(patient_id=p.id, code="bp", value=sys_, value2=dia, unit="mmHg", source="patient_reported",
                           observed_at=start + timedelta(days=2 * i, hours=7), note="Home diary", entered_by_id=clin.id))
    db.add(Observation(patient_id=p.id, code="spo2", value=96, unit="%", source="device", device="Fingertip pulse oximeter",
                       observed_at=now - timedelta(days=6), entered_by_id=clin.id))
    db.add(Observation(patient_id=p.id, code="weight", value=84.2, unit="kg", source="imported", note="Imported from pharmacy kiosk export",
                       observed_at=now - timedelta(days=20), entered_by_id=clin.id))
    db.commit()


def seed_rule(db: Session) -> None:
    """A draft rule for the demo, written by the demo clinician. It does nothing until a reviewer approves it (MON-03)."""
    clin = db.scalar(select(User).where(User.email == "clinician@hin.test"))
    if clin is None or db.scalar(select(MonitorRule.id).where(MonitorRule.created_by_id == clin.id)):
        return
    db.add(MonitorRule(name="Home BP persistently high", code="bp", part="systolic", kind="above", amount=150, amount_unit="value",
                       consecutive=2, within_days=14, rationale="Synthetic demo rule: two systolic readings of 150 mmHg or more "
                       "within two weeks should be looked at by the treating clinician.", status="draft", created_by_id=clin.id))
    db.commit()


def seed_pathways(db: Session) -> None:
    """Two draft alert pathways for the demo, written by the demo privacy admin. They route nothing until a clinical
    reviewer approves them (ESC-02)."""
    admin = db.scalar(select(User).where(User.email == "admin@hin.test"))
    rev = db.scalar(select(User).where(User.email == "reviewer@hin.test"))
    if admin is None or rev is None or db.scalar(select(AlertPathway.id).where(AlertPathway.created_by_id == admin.id)):
        return
    db.add(AlertPathway(name="Routine monitoring alerts", urgency="routine", first="treating_clinician", ack_minutes=24 * 60,
                        escalate_to_id=rev.id, rationale="Synthetic demo pathway: the treating clinician first; the clinical "
                        "reviewer if not acknowledged within one working day.", status="draft", created_by_id=admin.id))
    db.add(AlertPathway(name="Urgent alerts", urgency="urgent", first="treating_clinician", ack_minutes=15,
                        escalate_to_id=rev.id, rationale="Synthetic demo pathway: emergency-range readings go to the treating "
                        "clinician and escalate to the clinical reviewer after 15 minutes without acknowledgement.",
                        status="draft", created_by_id=admin.id))
    db.commit()
