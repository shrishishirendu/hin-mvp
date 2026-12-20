"""ESC-01..04 alerts: routed by an approved pathway, escalated when not acknowledged, closed with an outcome, and fixed
emergency guidance for emergency-range readings."""
from datetime import datetime, timedelta, timezone

from app.escalation import emergency
from app.escalation.service import sweep
from app.models import Alert, AuditEvent

THEO_Q = "/api/patients?q=SYN-100001"


def iso(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def theo(client, h):
    return client.get(THEO_Q, headers=h).json()[0]["id"]


def approve_pathways(client, reviewer):
    ps = client.get("/api/alert-pathways", headers=reviewer).json()
    for p in ps:
        if p["status"] == "draft":
            assert client.post(f"/api/alert-pathways/{p['id']}/decide", json={"decision": "approve"}, headers=reviewer).status_code == 200
    return {p["urgency"]: p for p in client.get("/api/alert-pathways", headers=reviewer).json() if p["status"] == "approved"}


def approve_demo_rule(client, reviewer):
    r = next(r for r in client.get("/api/monitor-rules", headers=reviewer).json() if r["name"] == "Home BP persistently high")
    return client.post(f"/api/monitor-rules/{r['id']}/decide", json={"decision": "approve"}, headers=reviewer).json()


def test_pathways_need_reviewer_approval_and_admins_never_see_content(client, clin, reviewer, admin):
    ps = client.get("/api/alert-pathways", headers=admin).json()
    assert {p["status"] for p in ps} == {"draft"} and len(ps) == 2
    people = client.get("/api/alert-pathways/people", headers=admin).json()
    rev_id = next(p["id"] for p in people if p["role"] == "reviewer")
    body = {"name": "Night urgent", "urgency": "urgent", "ack_minutes": 90, "escalate_to_id": rev_id, "rationale": "Synthetic test pathway"}
    assert client.post("/api/alert-pathways", json=body, headers=admin).status_code == 422          # urgent must escalate within 60 min
    assert client.post("/api/alert-pathways", json=body, headers=clin).status_code == 403            # only admins write pathways
    assert client.post("/api/alert-pathways", json={**body, "ack_minutes": 10}, headers=admin).status_code == 201
    p = ps[0]
    assert client.post(f"/api/alert-pathways/{p['id']}/decide", json={"decision": "approve"}, headers=admin).status_code == 403
    assert client.post(f"/api/alert-pathways/{p['id']}/decide", json={"decision": "reject"}, headers=reviewer).status_code == 422
    assert client.get("/api/alerts", headers=admin).status_code == 403
    assert client.get("/api/alert-stats", headers=admin).status_code == 200


def test_deviation_alert_routed_escalated_acknowledged_and_closed(client, clin, clin2, reviewer):
    pid = theo(client, clin)
    # Before any pathway is approved, an alert waits in the reviewers' queue.
    approve_demo_rule(client, reviewer)
    add = lambda s, d, days: client.post(f"/api/patients/{pid}/readings", headers=clin,  # noqa: E731
                                         json={"code": "bp", "value": s, "value2": d, "observed_at": iso(days), "source": "patient_reported"})
    add(156, 95, 2)
    assert add(158, 97, 1).json()["new_flags"] == 1
    mine = client.get("/api/alerts", headers=reviewer).json()
    assert len(mine) == 1 and mine[0]["assigned_to"] is None
    a = client.get(f"/api/alerts/{mine[0]['id']}", headers=reviewer).json()
    assert "No approved routine pathway" in a["routing_note"]
    # ESC-01: what changed, when, the evidence and its limits
    assert "156/95, 158/97" in a["what_changed"] and len(a["evidence"]) == 2 and a["evidence"][0]["source"] == "Patient-reported"
    assert a["limits"] and a["rule"]["name"] == "Home BP persistently high"
    # Approving the routine pathway routes the waiting alert to the treating clinician (who registered Theo).
    pws = approve_pathways(client, reviewer)
    assert client.get("/api/alerts", headers=clin).json()[0]["id"] == a["id"]
    assert client.get("/api/alerts", headers=clin2).json() == []                 # not theirs, cannot see Theo
    assert client.get(f"/api/alerts/{a['id']}", headers=clin2).status_code == 404
    assert client.get("/api/alerts/summary", headers=clin).json()["mine_open"] == 1
    # Nobody acknowledges within the pathway's time: it escalates to the reviewer.
    with client.db_factory() as db:
        al = db.get(Alert, a["id"])
        assert sweep(db) == 0
        assert abs((al.ack_due_at.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)) - timedelta(minutes=pws["routine"]["ack_minutes"])) < timedelta(minutes=1)
        al.ack_due_at = datetime.now(timezone.utc) - timedelta(seconds=1)   # the pathway's time has passed
        assert sweep(db) == 1
        db.commit()
    d = client.get(f"/api/alerts/{a['id']}", headers=reviewer).json()
    assert d["level"] == 2 and d["assigned_to"] == "Demo Clinical Reviewer" and [e["kind"] for e in d["events"]][-1] == "escalated"
    assert client.get(f"/api/alerts/{a['id']}", headers=clin).status_code == 200   # the first recipient still sees it
    # ESC-03: acknowledge, then close with an outcome and a note
    assert client.post(f"/api/alerts/{a['id']}/acknowledge", json={}, headers=reviewer).json()["status"] == "acknowledged"
    assert client.post(f"/api/alerts/{a['id']}/acknowledge", json={}, headers=reviewer).status_code == 409
    assert client.post(f"/api/alerts/{a['id']}/close", json={"outcome": "made_up", "note": "x" * 5}, headers=reviewer).status_code == 422
    assert client.post(f"/api/alerts/{a['id']}/close", json={"outcome": "arranged_review"}, headers=reviewer).status_code == 422
    assert client.post(f"/api/alerts/{a['id']}/close", json={"outcome": "arranged_review", "note": "GP review booked"}, headers=reviewer).status_code == 200
    d = client.get(f"/api/alerts/{a['id']}", headers=clin).json()
    assert d["status"] == "closed" and d["outcome_label"].startswith("Arranged") and [e["kind"] for e in d["events"]] == \
        ["raised", "routed", "routed", "escalated", "acknowledged", "closed"]
    st = client.get("/api/alert-stats", headers=reviewer).json()["by_rule"][0]
    assert st["alerts"] == 1 and st["escalated"] == 1 and st["outcomes"] == {"arranged_review": 1} and st["median_ack_minutes"] is not None
    # The flag clearing later is noted on the alert, not used to close it.
    add(132, 82, 0.5)
    assert client.get(f"/api/alerts/{a['id']}", headers=clin).json()["flag_cleared"]
    with client.db_factory() as db:
        assert db.query(AuditEvent).filter_by(object_type="alert", action="edit").count() == 2


def test_emergency_range_reading_raises_urgent_alert_with_fixed_guidance(client, clin, reviewer):
    pid = theo(client, clin)
    approve_pathways(client, reviewer)
    g = client.get("/api/emergency-guidance").json()   # public, no login
    assert "000" in g["headline"] and "not produced by AI" in g["not_ai"]
    r = client.post(f"/api/patients/{pid}/readings", headers=clin,
                    json={"code": "spo2", "value": 89, "observed_at": iso(0.01), "source": "device", "device": "Pulse oximeter"}).json()
    assert r["alert_id"] and r["emergency"]["version"] == emergency.GUIDANCE_VERSION
    a = client.get(f"/api/alerts/{r['alert_id']}", headers=clin).json()
    assert a["urgency"] == "urgent" and a["kind"] == "red_flag" and a["assigned_to"] == "Dr Demo Clinician"
    assert a["guidance"]["headline"].startswith("If this is an emergency") and "89" in a["what_changed"]
    assert client.get("/api/alerts", headers=clin).json()[0]["id"] == a["id"]           # urgent first
    # A clinician's own in-person reading shows the guidance but raises no alert: they are with the patient.
    r2 = client.post(f"/api/patients/{pid}/readings", headers=clin,
                     json={"code": "bp", "value": 190, "value2": 100, "observed_at": iso(0.005), "source": "clinician_verified"}).json()
    assert r2["alert_id"] is None and r2["emergency"]
    # Urgent pathway escalates after 15 minutes.
    with client.db_factory() as db:
        al = db.get(Alert, a["id"])
        assert timedelta(minutes=14) < al.ack_due_at.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc) <= timedelta(minutes=15)
        al.ack_due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        assert sweep(db) == 1
        db.commit()
        assert db.get(Alert, a["id"]).level == 2
    # Normal readings never do.
    assert client.post(f"/api/patients/{pid}/readings", headers=clin,
                       json={"code": "spo2", "value": 97, "observed_at": iso(0.001), "source": "device", "device": "Pulse oximeter"}).json()["alert_id"] is None


def test_import_flags_emergency_rows(client, clin, reviewer):
    pid = theo(client, clin)
    content = "measure,value,taken_at,unit\nbp,185/100," + iso(0.2) + ",mmHg\nbp,140/85," + iso(0.1) + ",mmHg"
    base = f"/api/patients/{pid}/readings/import"
    prev = client.post(base, json={"content": content, "source": "patient_reported"}, headers=clin).json()
    assert prev["red_flag_rows"] == [2] and prev["red_flags"] == 0
    done = client.post(base, json={"content": content, "source": "patient_reported", "dry_run": False}, headers=clin).json()
    assert done["red_flags"] == 1 and done["emergency"]
    assert len(client.get("/api/alerts", headers=reviewer).json()) == 1   # no urgent pathway yet: reviewers' queue


def test_emergency_check_limits():
    assert emergency.check("bp", 180, 90) and emergency.check("bp", 140, 121) and not emergency.check("bp", 150, 95)
    assert emergency.check("spo2", 91, None) and not emergency.check("spo2", 92, None)
    assert not emergency.check("weight", 300, None)
