import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import select

from .asr.pipeline import Worker
from .audit import install_append_only_guards, widen_status_columns
from .config import settings
from .db import Base, SessionLocal, add_missing_columns, engine
from .models import Role, User
from .profile import demo as demo_patient
from .routers import alerts, audio, audit_log, auth, extraction, glossary, monitoring, patients, reports, search, sessions, transcripts, users
from .security import hash_password

log = logging.getLogger("hin")

DEMO_USERS = [
    ("clinician@hin.test", "Dr Demo Clinician", Role.clinician),
    ("clinician2@hin.test", "Dr Second Clinician", Role.clinician),
    ("reviewer@hin.test", "Demo Clinical Reviewer", Role.reviewer),
    ("admin@hin.test", "Demo Privacy Admin", Role.admin),
]
DEMO_PASSWORD = "synthetic-demo-only"


def init_db(bind=engine, seed: bool = settings.seed_demo_users) -> None:
    add_missing_columns(bind)
    Base.metadata.create_all(bind)
    widen_status_columns(bind)
    install_append_only_guards(bind)
    if seed:
        with SessionLocal(bind=bind) as db:
            for email, name, role in DEMO_USERS:
                if not db.scalar(select(User).where(User.email == email)):
                    db.add(User(email=email, full_name=name, role=role, password_hash=hash_password(DEMO_PASSWORD)))
            db.commit()
            demo_patient.seed(db)
    email, password = settings.bootstrap_admin_email, settings.bootstrap_admin_password
    if email and password:
        if len(password) < 12:
            raise RuntimeError("HIN_BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters")
        with SessionLocal(bind=bind) as db:
            email = email.strip().lower()
            if not db.scalar(select(User).where(User.email == email)):
                db.add(User(email=email, full_name="Bootstrap admin", role=Role.admin, password_hash=hash_password(password)))
                db.commit()
                log.warning("Created bootstrap admin %s", email)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    worker = None
    if settings.run_worker:
        worker = Worker(SessionLocal)
        worker.start()
    yield
    if worker:
        worker.stop()


def create_app(with_lifespan: bool = True) -> FastAPI:
    app = FastAPI(lifespan=lifespan if with_lifespan else None, title="Healthcare Intelligence Network API", version="0.7.0",
                  description="MVP: consented recording, transcription and source-linked reports. Synthetic data only.")
    for r in (auth.router, users.router, sessions.router, audio.router, transcripts.router, extraction.router, reports.router, patients.router, monitoring.router, alerts.router, search.router, glossary.router, audit_log.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "environment": settings.environment, "version": app.version}

    return app


app = create_app()

