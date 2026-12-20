from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AuditEvent, Role, User
from ..schemas import AuditOut
from ..security import require_roles

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("", response_model=list[AuditOut])
def list_events(
    user_id: str | None = None, user_email: str | None = None, action: str | None = None, object_type: str | None = None,
    date_from: datetime | None = None, date_to: datetime | None = None,
    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
    db: Session = Depends(get_db), _: User = Depends(require_roles(Role.admin)),
):
    q = select(AuditEvent)
    if user_id:
        q = q.where(AuditEvent.user_id == user_id)
    if user_email:
        q = q.where(AuditEvent.user_email == user_email.strip().lower())
    if action:
        q = q.where(AuditEvent.action == action)
    if object_type:
        q = q.where(AuditEvent.object_type == object_type)
    if date_from:
        q = q.where(AuditEvent.at >= date_from)
    if date_to:
        q = q.where(AuditEvent.at <= date_to)
    return db.scalars(q.order_by(AuditEvent.id.desc()).offset(offset).limit(limit)).all()
