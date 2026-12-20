import os

import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as db_module
from app.db import get_db, make_engine
from app.main import create_app, init_db, DEMO_PASSWORD
from app.asr.engines import FakeEngine, set_engine
from app.storage import AudioStore, set_store


TEST_DB = os.getenv("HIN_TEST_DATABASE_URL")  # e.g. postgresql+psycopg://postgres@localhost:5432/hintest


@pytest.fixture()
def engine(tmp_path):
    if TEST_DB:
        eng = make_engine(TEST_DB)
        with eng.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    else:
        eng = make_engine(f"sqlite:///{tmp_path/'test.db'}")
    init_db(bind=eng, seed=True)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def fake_speech_engine(monkeypatch):
    from app.asr import diarize
    from app.extract.pipeline import set_extractor
    from app.extract.rules import RuleExtractor
    set_engine(FakeEngine())
    from app.report.compose import Composer
    from app.report.service import set_writer
    set_extractor(RuleExtractor())  # tests never call the Anthropic API
    set_writer(Composer())
    monkeypatch.setattr(diarize, "_embedder", diarize.BasicEmbedder())
    yield
    set_engine(None)
    set_extractor(None)
    set_writer(None)


@pytest.fixture()
def store(tmp_path):
    s = AudioStore(str(tmp_path / "audio"), key=None)
    set_store(s)
    return s


@pytest.fixture()
def client(engine, store, monkeypatch):
    Local = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(db_module, "SessionLocal", Local)
    app = create_app(with_lifespan=False)

    def _get_db():
        d = Local()
        try:
            yield d
        finally:
            d.close()

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        c.db_factory = Local
        yield c


def login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def clin(client):
    return login(client, "clinician@hin.test")


@pytest.fixture()
def clin2(client):
    return login(client, "clinician2@hin.test")


@pytest.fixture()
def reviewer(client):
    return login(client, "reviewer@hin.test")


@pytest.fixture()
def admin(client):
    return login(client, "admin@hin.test")


SESSION_BODY = {
    "department": "General practice",
    "interaction_type": "Doctor-patient consultation",
    "encounter_reference": "SYN-0001",
    "participants": [
        {"display_name": "Dr Synthetic", "role": "Clinician"},
        {"display_name": "Patient A (synthetic)", "role": "Patient"},
    ],
}


def make_session(client, headers, **overrides):
    body = {**SESSION_BODY, **overrides}
    r = client.post("/api/sessions", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def consent_all(client, headers, session):
    s = session
    for p in session["participants"]:
        r = client.put(f"/api/sessions/{session['id']}/participants/{p['id']}/consent",
                       json={"status": "given", "method": "verbal"}, headers=headers)
        assert r.status_code == 200, r.text
        s = r.json()
    return s
