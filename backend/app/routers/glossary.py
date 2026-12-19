"""The shared medical glossary (KNW-01): everyone signed in can read it, admins can add to it."""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..knowledge import TYPES, all_entries, current_version
from ..models import GlossaryEntry, Role, User
from ..security import current_user, require_roles

router = APIRouter(prefix="/api/glossary", tags=["glossary"])


class EntryIn(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    type: str
    abbreviations: list[str] = Field(default_factory=list, max_length=20)
    synonyms: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("type")
    @classmethod
    def known_type(cls, v: str) -> str:
        if v not in TYPES:
            raise ValueError(f"type must be one of {TYPES}")
        return v


def _entry(e) -> dict:
    return {"term": e.term, "type": e.type, "abbreviations": e.abbreviations, "synonyms": e.synonyms, "source": e.source}


@router.get("")
def list_glossary(db: Session = Depends(get_db), _: User = Depends(current_user)):
    entries = all_entries(db)
    return {"version": current_version(db), "count": len(entries), "types": TYPES, "entries": [_entry(e) for e in entries]}


@router.post("", status_code=201)
def add_entry(body: EntryIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.admin))):
    term = body.term.strip()
    if any(e.term.lower() == term.lower() for e in all_entries(db)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{term} is already in the glossary")
    g = GlossaryEntry(term=term, type=body.type, created_by_id=user.id,
                      abbreviations=[a.strip() for a in body.abbreviations if a.strip()],
                      synonyms=[x.strip() for x in body.synonyms if x.strip()])
    db.add(g)
    db.flush()
    version = current_version(db)
    audit.record(db, request, user, "create", "glossary_entry", str(g.id), {"term": term, "type": body.type, "version": version})
    db.commit()
    return {"version": version, "entry": {"term": g.term, "type": g.type, "abbreviations": g.abbreviations, "synonyms": g.synonyms, "source": "admin"}}
