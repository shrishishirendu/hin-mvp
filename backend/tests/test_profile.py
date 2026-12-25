"""PRF-01..04 patient health profile: matching, medicines and allergies with history, labelled readings, timeline."""
from datetime import date, datetime, timedelta, timezone

from app.models import AuditEvent
from app.profile import matching, readings

from .conftest import make_session
from .test_extraction import run_extraction, transcribed, with_gp_transcript

REVIEWER = {"reviewer_email": "reviewer@hin.test"}
THEO = {"mrn": "SYN-100001", "given_name": "Theo", "family_name": "Marsh", "date_of_birth": "1961-03-14"}


def approve_gp(client, clin, reviewer, patient=None, patient_id=None):
    extra = {**REVIEWER, **({"patient": patient} if patient else {}), **({"patient_id": patient_id} if patient_id else {})}
    s = transcribed(client, clin, **extra)
    with_gp_transcript(client, s)
    run_extraction(client)
    base = f"/api/sessions/{s['id']}"
    client.post(f"{base}/report/submit", headers=clin)
    x = client.get(f"{base}/extraction", headers=reviewer).json()
    for i in [i for i in x["findings"] + x["actions"] if i["review_status"] == "open"]:
        body = {"decision": "correct", "text": "amlodipine"} if i["type"] == "medicine" else {"decision": "confirm"}
        assert client.post(f"{base}/extraction/items/{i['id']}/review", json=body, headers=reviewer).status_code == 200
    client.post(f"{base}/report/generate", headers=reviewer)
    r = client.post(f"{base}/report/approve", headers=reviewer)
    assert r.status_code == 200, r.text
    return s


def test_matching_links_only_certain_matches(client, clin, reviewer):
    # The demo patient (synthetic) exists: same MRN, name and birth date links straight away.
    s = make_session(client, clin, patient=THEO)
    assert s["patient"]["mrn"] == "SYN-100001" and s["patient_match"]["status"] == "linked"
    # No MRN, exact name and birth date: one patient agrees, so it links.
    s = make_session(client, clin, patient={**THEO, "mrn": None})
    assert s["patient_match"]["status"] == "linked"
    # A slip in the birth date (day and month swapped) is never guessed: it waits for a person, with the candidate.
    s = make_session(client, clin, patient={**THEO, "mrn": None, "date_of_birth": "1961-03-14".replace("03-14", "03-04")}, **REVIEWER)
    assert s["patient"] is None and s["patient_match"]["status"] == "needs_review"
    # The MRN belongs to Theo but the name does not: also a person's call.
    s2 = make_session(client, clin, patient={**THEO, "given_name": "Thea"})
    assert s2["patient_match"]["status"] == "needs_review"
    # A brand new person gets a synthetic MRN.
    s3 = make_session(client, clin, patient={"given_name": "Ada", "family_name": "Quill", "date_of_birth": "1990-07-01"})
    assert s3["patient_match"]["status"] == "created" and s3["patient"]["mrn"].startswith("SYN-")

    queue = client.get("/api/patient-matches", headers=reviewer).json()
    assert [q["session_id"] for q in queue] == [s["id"]]  # the reviewer sees only sessions assigned to them
    item = queue[0]
    assert item["candidates"][0]["mrn"] == "SYN-100001" and item["candidates"][0]["differs"] == ["date_of_birth"]
    r = client.post(f"/api/sessions/{s['id']}/patient-match", json={"decision": "link", "patient_id": item["candidates"][0]["id"]}, headers=reviewer)
    assert r.status_code == 200 and r.json()["status"] == "resolved" and r.json()["decided_by"] == "Demo Clinical Reviewer"
    assert client.get("/api/patient-matches", headers=reviewer).json() == []
    # Resolving twice is refused; the clinician registers the other one as new, and it gets its own MRN.
    assert client.post(f"/api/sessions/{s['id']}/patient-match", json={"decision": "new"}, headers=clin).status_code == 409
    r = client.post(f"/api/sessions/{s2['id']}/patient-match", json={"decision": "new"}, headers=clin)
    assert r.status_code == 200 and r.json()["patient"]["mrn"] != "SYN-100001" and r.json()["patient"]["given_name"] == "Thea"


def test_registering_a_patient_refuses_duplicates(client, clin, admin):
    r = client.post("/api/patients", json={**THEO, "mrn": None}, headers=clin)
    assert r.status_code == 409 and r.json()["detail"]["candidates"][0]["mrn"] == "SYN-100001"
    near = {**THEO, "mrn": None, "family_name": "Marsch"}
    r = client.post("/api/patients", json=near, headers=clin)
    assert r.status_code == 409 and "similar" in r.json()["detail"]["message"]
    r = client.post("/api/patients", json={**near, "confirm_new": True}, headers=clin)
    assert r.status_code == 201
    assert client.post("/api/patients", json={**THEO, "given_name": "Theodore", "confirm_new": True}, headers=clin).status_code == 409  # MRN taken
    assert client.post("/api/patients", json={**THEO, "date_of_birth": "2999-01-01"}, headers=clin).status_code == 422
    assert client.get("/api/patients", headers=admin).json() == []


def test_approved_report_fills_medicines_allergies_and_readings_with_sources(client, clin, reviewer):
    theo = client.get("/api/patients?q=Marsh", headers=clin).json()[0]
    before = client.get(f"/api/patients/{theo['id']}", headers=clin).json()
    assert [m["name"] for m in before["medicines"]] == ["amlodipine"] and before["allergies"] == []
    s = transcribed(client, clin, patient=THEO, **REVIEWER)
    with_gp_transcript(client, s)
    run_extraction(client)
    # Nothing reaches the profile before approval.
    assert client.get(f"/api/patients/{theo['id']}", headers=clin).json()["allergies"] == []
    s = approve_gp(client, clin, reviewer, patient=THEO)
    prof = client.get(f"/api/patients/{theo['id']}", headers=clin).json()
    pen = prof["allergies"][0]
    assert pen["name"] == "penicillin" and pen["reaction"] == "rash"
    assert pen["history"][0]["change"] == "added" and pen["history"][0]["source"]["quote"] == "Penicillin"
    aml = prof["medicines"][0]
    assert aml["dose"] == "5 mg" and [h["change"] for h in aml["history"]] == ["confirmed", "added"]  # "5 milligrams" said = "5 mg" on file
    assert aml["history"][0]["provenance"] == "encounter" and aml["history"][1]["provenance"] == "clinician_entered"
    enc = [r for r in prof["readings"] if r["source"] == "clinician_verified"]
    assert {(r["code"], r["value"], r["unit"]) for r in enc} == {("bp", "142/88", "mmHg"), ("temp", "36.9", "°C"), ("spo2", "97", "%")}
    bp = next(r for r in enc if r["code"] == "bp")
    assert bp["unit_assumed"] and bp["origin"]["session_id"] == s["id"] and "142 over 88" in bp["origin"]["quote"]
    assert {r["source_label"] for r in prof["readings"]} == {"Clinician-verified", "Patient-reported", "Device", "Imported"}
    # The approval is audited with counts only.
    with client.db_factory() as db:
        ev = db.query(AuditEvent).filter_by(action="approve", object_type="report").order_by(AuditEvent.id.desc()).first()
        assert ev.detail["profile"] == {"medicines": 1, "allergies": 1, "readings": 3, "readings_skipped": 0, "flags": 0}
    # Amending and re-approving replaces what this encounter contributed instead of doubling it.
    base = f"/api/sessions/{s['id']}/report"
    client.post(f"{base}/amend", json={"reason": "Typo in the summary"}, headers=clin)
    client.post(f"{base}/submit", headers=clin)
    assert client.post(f"{base}/approve", headers=reviewer).status_code == 200
    prof = client.get(f"/api/patients/{theo['id']}", headers=clin).json()
    assert len([r for r in prof["readings"] if r["source"] == "clinician_verified"]) == 3
    assert len(prof["allergies"][0]["history"]) == 1


def test_misheard_values_are_not_turned_into_readings():
    assert readings.parse("bp", "140 to over 88") is None
    assert readings.parse("bp", "142/88") == (142.0, 88.0) and readings.parse("temp", "36.9") == (36.9, None)
    assert not readings.in_range("temp", 98.6, None)  # Fahrenheit said as Celsius is refused, not stored
    assert matching.near_dob(date(1961, 3, 14), date(1961, 3, 4)) and not matching.near_dob(date(1961, 3, 14), date(1970, 1, 1))


def test_manual_changes_readings_and_verification(client, clin, clin2, reviewer):
    theo = client.get("/api/patients?q=SYN-100001", headers=clin).json()[0]
    base = f"/api/patients/{theo['id']}"
    aml = client.get(base, headers=clin).json()["medicines"][0]
    assert client.post(f"{base}/facts/{aml['id']}/change", json={"status": "stopped"}, headers=clin).status_code == 422  # must say why
    r = client.post(f"{base}/facts/{aml['id']}/change", json={"status": "stopped", "note": "Ankle swelling"}, headers=clin)
    assert r.json() == {"id": aml["id"], "change": "stopped", "status": "stopped"}
    r = client.post(f"{base}/facts", json={"kind": "medicine", "name": "Perindopril", "dose": "4 mg", "frequency": "once daily", "note": "Switched"}, headers=clin)
    assert r.status_code == 201 and r.json()["change"] == "added"
    meds = {m["name"]: m for m in client.get(base, headers=clin).json()["medicines"]}
    assert meds["amlodipine"]["status"] == "stopped" and meds["amlodipine"]["history"][0]["note"] == "Ankle swelling"
    assert client.post(f"{base}/facts", json={"kind": "allergy", "name": "x"}, headers=reviewer).status_code == 403

    now = datetime.now(timezone.utc)
    ok = {"code": "bp", "value": 150, "value2": 95, "observed_at": (now - timedelta(hours=1)).isoformat(), "source": "patient_reported"}
    assert client.post(f"{base}/readings", json={**ok, "value2": None}, headers=clin).status_code == 422
    assert client.post(f"{base}/readings", json={**ok, "code": "temp", "value": 98.6, "value2": None}, headers=clin).status_code == 422
    assert client.post(f"{base}/readings", json={**ok, "source": "device"}, headers=clin).status_code == 422  # name the device
    assert client.post(f"{base}/readings", json={**ok, "observed_at": (now + timedelta(days=1)).isoformat()}, headers=clin).status_code == 422
    rid = client.post(f"{base}/readings", json=ok, headers=clin).json()["id"]
    r = client.post(f"{base}/readings/{rid}/verify", headers=clin)
    assert r.json()["source_label"] == "Clinician-verified (patient-reported)"
    assert client.post(f"{base}/readings/{rid}/verify", headers=clin).status_code == 409
    # Another clinician with no session for this patient cannot see the profile.
    assert client.get(base, headers=clin2).status_code == 404
    assert client.get(base, headers=reviewer).status_code == 404


def test_timeline_orders_everything_with_sources_and_hides_unshared_quotes(client, clin, clin2, reviewer):
    s = approve_gp(client, clin, reviewer, patient=THEO)
    theo = s["patient"]
    tl = client.get(f"/api/patients/{theo['id']}/timeline", headers=clin).json()["entries"]
    kinds = {e["kind"] for e in tl}
    assert {"encounter", "report", "medicine", "allergy", "reading"} <= kinds
    ats = [datetime.fromisoformat(str(e["at"]).replace("Z", "+00:00")) for e in tl]
    ats = [a if a.tzinfo else a.replace(tzinfo=timezone.utc) for a in ats]
    assert ats == sorted(ats, reverse=True)
    pen = next(e for e in tl if e["kind"] == "allergy")
    assert pen["source"]["session_id"] == s["id"] and pen["source"]["quote"] == "Penicillin" and pen["source"]["visible"]
    # The reviewer of this session sees the patient too. Another clinician's later session links the same patient:
    # they see the profile, but not the quotes from a session they were not part of.
    assert client.get(f"/api/patients/{theo['id']}/timeline", headers=reviewer).status_code == 200
    make_session(client, clin2, patient=THEO)
    tl2 = client.get(f"/api/patients/{theo['id']}/timeline", headers=clin2).json()["entries"]
    pen2 = next(e for e in tl2 if e["kind"] == "allergy")
    assert pen2["source"]["visible"] is False and pen2["source"]["quote"] is None
    enc = [e for e in tl2 if e["kind"] == "encounter" and e["session_id"] == s["id"]][0]
    assert enc["encounter_reference"] is None


def test_profile_links_late_when_match_resolved_after_approval(client, clin, reviewer):
    s = approve_gp(client, clin, reviewer, patient={**THEO, "mrn": None, "date_of_birth": "1961-03-15"})
    assert s["patient"] is None
    theo = client.get("/api/patients?q=Marsh", headers=clin).json()[0]
    assert client.get(f"/api/patients/{theo['id']}", headers=clin).json()["allergies"] == []
    client.post(f"/api/sessions/{s['id']}/patient-match", json={"decision": "link", "patient_id": theo["id"]}, headers=reviewer)
    assert client.get(f"/api/patients/{theo['id']}", headers=clin).json()["allergies"][0]["name"] == "penicillin"
