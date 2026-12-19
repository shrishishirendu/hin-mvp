"""REC-01 sessions, REC-02 consent, RPT-06 session list."""
from .conftest import SESSION_BODY, consent_all, make_session


def test_create_session_requires_lists_and_two_participants(client, clin):
    bad = [
        {**SESSION_BODY, "department": "Not a department"},
        {**SESSION_BODY, "interaction_type": "Chat"},
        {**SESSION_BODY, "participants": SESSION_BODY["participants"][:1]},
        {**SESSION_BODY, "participants": [{"display_name": "A", "role": "Wizard"}, {"display_name": "B", "role": "Patient"}]},
        {**SESSION_BODY, "encounter_reference": ""},
    ]
    for body in bad:
        assert client.post("/api/sessions", json=body, headers=clin).status_code == 422


def test_session_gets_id_timestamp_and_starts_without_audio(client, clin):
    s = make_session(client, clin)
    assert s["id"] and s["created_at"] and s["audio"] is None
    assert s["status"] == "awaiting_consent"
    assert [p["consent_status"] for p in s["participants"]] == ["pending", "pending"]


def test_recording_blocked_until_everyone_consents(client, clin):
    s = make_session(client, clin)
    start = lambda: client.post(f"/api/sessions/{s['id']}/audio/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    assert start().status_code == 409
    p0 = s["participants"][0]
    r = client.put(f"/api/sessions/{s['id']}/participants/{p0['id']}/consent", json={"status": "given", "method": "verbal"}, headers=clin)
    assert r.json()["status"] == "awaiting_consent"
    assert start().status_code == 409
    s = consent_all(client, clin, s)
    assert s["status"] == "ready_to_record"
    assert start().status_code == 200


def test_consent_records_who_and_when(client, clin):
    s = consent_all(client, clin, make_session(client, clin))
    me = client.get("/api/auth/me", headers=clin).json()
    for p in s["participants"]:
        assert p["consent_captured_by_id"] == me["id"] and p["consent_at"] and p["consent_method"] == "verbal"


def test_declined_consent_keeps_session_without_audio(client, clin):
    s = make_session(client, clin)
    p = s["participants"][1]
    r = client.put(f"/api/sessions/{s['id']}/participants/{p['id']}/consent", json={"status": "declined", "method": "verbal"}, headers=clin)
    assert r.json()["status"] == "consent_declined"
    r = client.post(f"/api/sessions/{s['id']}/audio/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    assert r.status_code == 409
    listed = client.get("/api/sessions", headers=clin).json()[0]
    assert listed["consent_summary"] == "declined" and listed["has_audio"] is False


def test_consent_value_must_be_given_or_declined(client, clin):
    s = make_session(client, clin)
    p = s["participants"][0]
    r = client.put(f"/api/sessions/{s['id']}/participants/{p['id']}/consent", json={"status": "pending", "method": "verbal"}, headers=clin)
    assert r.status_code == 422


def test_session_list_newest_first_with_status_filter(client, clin):
    a = make_session(client, clin, encounter_reference="SYN-A")
    b = consent_all(client, clin, make_session(client, clin, encounter_reference="SYN-B"))
    items = client.get("/api/sessions", headers=clin).json()
    assert [i["id"] for i in items] == [b["id"], a["id"]]
    assert items[0]["consent_summary"] == "2 of 2 given"
    only = client.get("/api/sessions", params={"status_filter": "ready_to_record"}, headers=clin).json()
    assert [i["id"] for i in only] == [b["id"]]
