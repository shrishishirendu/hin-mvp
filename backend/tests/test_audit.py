"""PLT-02: every audited action writes exactly one append-only event."""
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError

from app.models import AuditEvent

from .conftest import consent_all, login, make_session


def count(client, **where):
    with client.db_factory() as db:
        q = select(func.count()).select_from(AuditEvent)
        for k, v in where.items():
            q = q.where(getattr(AuditEvent, k) == v)
        return db.scalar(q)


def test_login_writes_one_event(client):
    before = count(client, action="login")
    login(client, "clinician@hin.test")
    assert count(client, action="login") == before + 1


def test_each_action_writes_exactly_one_event(client, clin, admin):
    total = count(client)
    s = make_session(client, clin)
    assert count(client) == total + 1 and count(client, action="create", object_type="session") == 1

    total = count(client)
    client.get(f"/api/sessions/{s['id']}", headers=clin)
    assert count(client) == total + 1 and count(client, action="view") == 1

    total = count(client)
    s = consent_all(client, clin, s)
    assert count(client) == total + 2 and count(client, action="edit", object_type="consent") == 2

    client.post(f"/api/sessions/{s['id']}/audio/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    client.put(f"/api/sessions/{s['id']}/audio/chunks/0", content=b"abc", headers=clin)
    total = count(client)
    client.post(f"/api/sessions/{s['id']}/audio/complete", json={"total_chunks": 1}, headers=clin)
    assert count(client) == total + 1 and count(client, action="create", object_type="audio") == 1

    total = count(client)
    client.get(f"/api/sessions/{s['id']}/audio", headers=clin)
    assert count(client) == total + 1 and count(client, action="play") == 1

    total = count(client)
    client.post("/api/users", headers=admin, json={"email": "x@hin.test", "full_name": "X", "role": "reviewer", "password": "long-enough-pass"})
    assert count(client) == total + 1


def test_event_holds_required_fields(client, clin):
    s = make_session(client, clin)
    with client.db_factory() as db:
        e = db.scalars(select(AuditEvent).where(AuditEvent.object_id == s["id"])).one()
    assert e.user_id and e.role == "clinician" and e.action == "create" and e.object_type == "session"
    assert e.at is not None and e.source_ip


@pytest.mark.parametrize("sql", ["UPDATE audit_events SET action='view'", "DELETE FROM audit_events"])
def test_audit_table_is_append_only(client, sql):
    login(client, "clinician@hin.test")
    with client.db_factory() as db:
        with pytest.raises(DatabaseError, match="append-only"):
            db.execute(text(sql))
            db.commit()


def test_admin_filters_audit(client, clin, admin):
    make_session(client, clin)
    r = client.get("/api/audit", params={"user_email": "clinician@hin.test", "action": "create"}, headers=admin)
    assert r.status_code == 200
    events = r.json()
    assert len(events) == 1 and events[0]["object_type"] == "session"
    r = client.get("/api/audit", params={"date_from": "2999-01-01T00:00:00Z"}, headers=admin)
    assert r.json() == []
