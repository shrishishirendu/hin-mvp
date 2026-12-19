"""Audit trail (PLT-02). Every audited action writes exactly one row; rows cannot be changed or removed."""
from fastapi import Request
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .models import AuditEvent, User

ACTIONS = {"login", "create", "view", "play", "edit", "approve", "export", "delete", "withdraw"}


def record(db: Session, request: Request | None, user: User | None, action: str, object_type: str,
           object_id: str | None = None, detail: dict | None = None) -> AuditEvent:
    """Add an audit event to the current transaction. The caller commits, so the event and the change land together."""
    if action not in ACTIONS:
        raise ValueError(f"Unknown audit action: {action}")
    ip = None
    if request is not None:
        fwd = request.headers.get("x-forwarded-for")
        ip = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else None)
    event = AuditEvent(
        user_id=user.id if user else None, user_email=user.email if user else None,
        role=user.role.value if user else None, action=action, object_type=object_type,
        object_id=object_id, source_ip=ip, detail=detail,
    )
    db.add(event)
    return event


def install_append_only_guards(engine: Engine) -> None:
    """Reject UPDATE and DELETE on audit_events at the database level."""
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("""
                CREATE OR REPLACE FUNCTION audit_events_append_only() RETURNS trigger AS $$
                BEGIN RAISE EXCEPTION 'audit_events is append-only'; END; $$ LANGUAGE plpgsql;
            """))
            conn.execute(text("DROP TRIGGER IF EXISTS audit_events_no_change ON audit_events"))
            conn.execute(text("""
                CREATE TRIGGER audit_events_no_change BEFORE UPDATE OR DELETE ON audit_events
                FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()
            """))
            conn.execute(text("DROP TRIGGER IF EXISTS audit_events_no_truncate ON audit_events"))
            conn.execute(text("""
                CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events
                FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only()
            """))
        elif engine.dialect.name == "sqlite":
            for op in ("UPDATE", "DELETE"):
                conn.execute(text(f"""
                    CREATE TRIGGER IF NOT EXISTS audit_events_no_{op.lower()} BEFORE {op} ON audit_events
                    BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END
                """))


def widen_status_columns(engine: Engine) -> None:
    """Sprint 1 databases stored statuses in short VARCHARs; new values (withdrawn) need room. Safe to run every start."""
    if engine.dialect.name != "postgresql":
        return  # SQLite does not enforce VARCHAR length
    with engine.begin() as conn:
        for table, column in (("recording_sessions", "status"), ("participants", "consent_status")):
            conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR(32)"))
