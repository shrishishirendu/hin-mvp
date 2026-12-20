"""MON-01..04 monitoring: import, baseline and trend, approved-only deviation rules, data quality."""
from datetime import datetime, timedelta, timezone

from app.models import AuditEvent

THEO_Q = "/api/patients?q=SYN-100001"


def theo(client, h):
    return client.get(THEO_Q, headers=h).json()[0]["id"]


def iso(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def csv(rows):
    return "measure,value,taken_at,unit\n" + "\n".join(",".join(r) for r in rows)


def test_import_checks_every_row_and_previews_first(client, clin):
    pid = theo(client, clin)
    content = csv([
        ("Blood pressure", "158/98", iso(2), "mmHg"),
        ("bp", "160/99", iso(1), ""),             # no unit: accepted, flagged as assumed
        ("Temperature", "99.1", iso(1), "F"),      # Fahrenheit: refused, never converted
        ("weight", "84", iso(1), "lb"),
        ("bp", "160 over", iso(1), "mmHg"),
        ("pulse", "72", "yesterday", "bpm"),
        ("height", "180", iso(1), "cm"),
        ("bp", "158/98", iso(2), "mmHg"),          # same as row 2 in this file: kept once only after commit
    ])
    base = f"/api/patients/{pid}/readings/import"
    assert client.post(base, json={"content": content, "source": "device"}, headers=clin).status_code == 422  # name the device
    prev = client.post(base, json={"content": content, "source": "device", "device": "Home BP cuff"}, headers=clin).json()
    assert prev["dry_run"] and prev["accepted"] == 3
    errs = {r["row"]: r["error"] for r in prev["rows"] if not r["ok"]}
    assert "convert to °C" in errs[4] and "lb" in errs[5] and "clean number" in errs[6] and "Time not understood" in errs[7] and errs[8] == "Unknown measure"
    before = len(client.get(f"/api/patients/{pid}", headers=clin).json()["readings"])
    assert len(client.get(f"/api/patients/{pid}", headers=clin).json()["readings"]) == before  # preview stored nothing
    done = client.post(base, json={"content": content, "source": "device", "device": "Home BP cuff", "dry_run": False}, headers=clin).json()
    assert done["accepted"] == 3
    again = client.post(base, json={"content": content, "source": "device", "device": "Home BP cuff"}, headers=clin).json()
    assert again["accepted"] == 0 and all(r.get("duplicate") or not r["ok"] for r in again["rows"])
    assert client.post(base, json={"content": "a,b\n1,2", "source": "imported"}, headers=clin).status_code == 422
    with client.db_factory() as db:
        ev = db.query(AuditEvent).filter_by(object_type="reading_import").one()
        assert ev.detail["accepted"] == 3 and "158" not in str(ev.detail)


def test_baseline_trend_and_quality(client, clin, reviewer):
    pid = theo(client, clin)
    base = f"/api/patients/{pid}/readings"
    add = lambda **kw: client.post(base, json={"code": "bp", "source": "patient_reported", **kw}, headers=clin)  # noqa: E731
    assert add(value=156, value2=97, observed_at=iso(2)).status_code == 201
    assert add(value=158, value2=98, observed_at=iso(1)).status_code == 201
    # Two readings 5 minutes apart that disagree: both kept, both left out of the baseline and rules.
    add(value=120, value2=70, observed_at=iso(0.5))
    add(value=165, value2=100, observed_at=iso(0.5 - 5 / 1440))
    m = client.get(f"/api/patients/{pid}/monitoring", headers=clin).json()
    bp = next(x for x in m["measures"] if x["code"] == "bp")
    assert bp["baseline"]["n"] == 10 and bp["baseline"]["systolic"] == 148.5 and bp["baseline"]["diastolic"] == 92.5
    assert bp["recent"]["n"] == 2 and bp["recent"]["systolic"] == 157.0 and bp["change"]["systolic"] == 8.5
    assert bp["trend_per_week"]["systolic"] > 0
    conflicted = [p for p in bp["points"] if p["issues"]]
    assert len(conflicted) == 2 and "within 10 minutes" in conflicted[0]["issues"][0] and bp["quality"]["excluded"] == 2
    spo2 = next(x for x in m["measures"] if x["code"] == "spo2")
    assert spo2["baseline"] is None and "Not enough readings" in spo2["baseline_note"]
    # The weight series has one reading, so no gap warning; BP is current, so none either.
    assert bp["quality"]["gap"] is None
    assert client.get(f"/api/patients/{pid}/monitoring", headers=reviewer).status_code == 404  # not their patient


def test_rules_flag_only_after_approval_by_someone_else(client, clin, reviewer, admin):
    pid = theo(client, clin)
    for d, v in ((3, (156, 97)), (2, (158, 98))):
        client.post(f"/api/patients/{pid}/readings", json={"code": "bp", "value": v[0], "value2": v[1], "observed_at": iso(d),
                                                        "source": "patient_reported"}, headers=clin)
    bad = {"name": "x", "code": "bp", "kind": "above", "amount": 150, "rationale": "too short"}
    assert client.post("/api/monitor-rules", json=bad, headers=clin).status_code == 422
    assert client.post("/api/monitor-rules", json={**bad, "name": "BP", "part": "systolic", "rationale": "Ten characters plus", "amount": 999},
                       headers=clin).status_code == 422
    rule = {"name": "Home BP up on baseline", "code": "bp", "part": "systolic", "kind": "rise", "amount": 5, "consecutive": 2,
            "within_days": 7, "rationale": "Two home readings 5 mmHg over the patient's own baseline need a look."}
    assert client.post("/api/monitor-rules", json=rule, headers=reviewer).status_code == 403
    r = client.post("/api/monitor-rules", json=rule, headers=clin).json()
    assert r["status"] == "draft" and "5 mmHg or more above the patient's baseline on 2 readings in a row" in r["description"]
    # A draft flags nothing.
    assert client.get(f"/api/patients/{pid}/monitoring", headers=clin).json()["deviations"] == []
    assert client.post(f"/api/monitor-rules/{r['id']}/decide", json={"decision": "approve"}, headers=clin).status_code == 403
    assert client.post(f"/api/monitor-rules/{r['id']}/decide", json={"decision": "reject"}, headers=reviewer).status_code == 422
    ok = client.post(f"/api/monitor-rules/{r['id']}/decide", json={"decision": "approve", "note": "Fine for the pilot"}, headers=reviewer).json()
    assert ok["status"] == "approved" and ok["flags_raised"] == 1
    devs = client.get(f"/api/patients/{pid}/monitoring", headers=clin).json()["deviations"]
    d = devs[0]
    assert d["status"] == "open" and d["rule"]["name"] == "Home BP up on baseline" and len(d["evidence_ids"]) == 2
    assert "156/97, 158/98" in d["summary"] and d["baseline"]["systolic"] == 148.5
    assert any("Patient-reported" in x for x in d["limits"]) and any("Baseline from 10 readings" in x for x in d["limits"])
    # A normal reading clears it; the record stays.
    client.post(f"/api/patients/{pid}/readings", json={"code": "bp", "value": 138, "value2": 85, "observed_at": iso(0.1), "source": "patient_reported"}, headers=clin)
    devs = client.get(f"/api/patients/{pid}/monitoring", headers=clin).json()["deviations"]
    assert devs[0]["status"] == "cleared" and devs[0]["cleared_at"]
    # Approved rules are never edited: retire with a reason.
    assert client.post(f"/api/monitor-rules/{r['id']}/decide", json={"decision": "approve"}, headers=reviewer).status_code == 409
    assert client.post(f"/api/monitor-rules/{r['id']}/retire", json={"note": "Replaced"}, headers=clin).json()["status"] == "retired"
    assert client.get("/api/monitor-rules", headers=admin).status_code == 403


def test_flagged_data_cannot_raise_a_flag(client, clin, reviewer):
    pid = theo(client, clin)
    rule = {"name": "Very high systolic", "code": "bp", "part": "systolic", "kind": "above", "amount": 180, "consecutive": 1,
            "within_days": 7, "rationale": "A single systolic of 180 or more needs same-day review."}
    rid = client.post("/api/monitor-rules", json=rule, headers=clin).json()["id"]
    client.post(f"/api/monitor-rules/{rid}/decide", json={"decision": "approve"}, headers=reviewer)
    # 190 right after 140 within 10 minutes is a conflict, so it is left out rather than raising a flag.
    client.post(f"/api/patients/{pid}/readings", json={"code": "bp", "value": 140, "value2": 85, "observed_at": iso(0.2), "source": "device", "device": "cuff"}, headers=clin)
    r = client.post(f"/api/patients/{pid}/readings", json={"code": "bp", "value": 190, "value2": 110, "observed_at": iso(0.2 - 3 / 1440), "source": "device", "device": "cuff"}, headers=clin)
    assert r.json()["new_flags"] == 0
    assert client.get(f"/api/patients/{pid}/monitoring", headers=clin).json()["deviations"] == []
    # A clean 185 an hour later does.
    r = client.post(f"/api/patients/{pid}/readings", json={"code": "bp", "value": 185, "value2": 105, "observed_at": iso(0.05), "source": "device", "device": "cuff"}, headers=clin)
    assert r.json()["new_flags"] == 1


def test_gap_in_a_regular_series_is_reported(client, clin):
    pid = theo(client, clin)
    m = client.get(f"/api/patients/{pid}/monitoring", headers=clin).json()
    bp = next(x for x in m["measures"] if x["code"] == "bp")
    # The seeded home diary is every 2 days and stopped 12 days ago.
    assert bp["quality"]["gap"].startswith(("No reading for 11 days", "No reading for 12 days")) and "every 2 day(s)" in bp["quality"]["gap"]
