"""PLT-01: sign-in with three roles."""
import pytest

from .conftest import login, make_session

DATA_ENDPOINTS = [
    ("get", "/api/sessions"), ("post", "/api/sessions"), ("get", "/api/sessions/x"),
    ("get", "/api/sessions/x/audio"), ("post", "/api/sessions/x/audio/start"), ("get", "/api/users"),
    ("get", "/api/audit"), ("get", "/api/auth/me"), ("get", "/api/vocab"),
]


@pytest.mark.parametrize("method,path", DATA_ENDPOINTS)
def test_unauthenticated_requests_get_401(client, method, path):
    assert getattr(client, method)(path).status_code == 401


def test_bad_token_gets_401(client):
    assert client.get("/api/sessions", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_wrong_password_rejected(client):
    r = client.post("/api/auth/login", json={"email": "clinician@hin.test", "password": "wrong-password"})
    assert r.status_code == 401


def test_clinician_sees_only_own_or_member_sessions(client, clin, clin2):
    mine = make_session(client, clin)
    shared = make_session(client, clin, encounter_reference="SYN-0002", member_emails=["clinician2@hin.test"])
    other = make_session(client, clin2, encounter_reference="SYN-0003")
    ids = {s["id"] for s in client.get("/api/sessions", headers=clin2).json()}
    assert ids == {shared["id"], other["id"]}
    assert client.get(f"/api/sessions/{mine['id']}", headers=clin2).status_code == 404
    assert client.get(f"/api/sessions/{shared['id']}", headers=clin2).status_code == 200


def test_reviewer_sees_only_assigned(client, clin, reviewer):
    assigned = make_session(client, clin, reviewer_email="reviewer@hin.test")
    make_session(client, clin, encounter_reference="SYN-0009")
    ids = [s["id"] for s in client.get("/api/sessions", headers=reviewer).json()]
    assert ids == [assigned["id"]]


def test_reviewer_cannot_create_sessions(client, reviewer):
    from .conftest import SESSION_BODY
    assert client.post("/api/sessions", json=SESSION_BODY, headers=reviewer).status_code == 403


def test_admin_manages_users_and_reads_audit_but_not_sessions(client, clin, admin):
    s = make_session(client, clin)
    assert client.get("/api/users", headers=admin).status_code == 200
    assert client.get("/api/audit", headers=admin).status_code == 200
    assert client.get("/api/sessions", headers=admin).json() == []
    assert client.get(f"/api/sessions/{s['id']}", headers=admin).status_code == 403
    assert client.get(f"/api/sessions/{s['id']}/audio", headers=admin).status_code == 403


def test_non_admin_cannot_manage_users_or_read_audit(client, clin, reviewer):
    for h in (clin, reviewer):
        assert client.get("/api/users", headers=h).status_code == 403
        assert client.get("/api/audit", headers=h).status_code == 403


def test_admin_creates_user_who_can_log_in(client, admin):
    r = client.post("/api/users", headers=admin, json={"email": "New@hin.test", "full_name": "New Nurse Clinician",
                                                       "role": "clinician", "password": "long-enough-pass"})
    assert r.status_code == 201
    tok = client.post("/api/auth/login", json={"email": "new@hin.test", "password": "long-enough-pass"})
    assert tok.status_code == 200


def test_deactivated_user_loses_access(client, admin, clin):
    users = client.get("/api/users", headers=admin).json()
    uid = next(u["id"] for u in users if u["email"] == "clinician@hin.test")
    assert client.patch(f"/api/users/{uid}", json={"is_active": False}, headers=admin).status_code == 200
    assert client.get("/api/sessions", headers=clin).status_code == 401
