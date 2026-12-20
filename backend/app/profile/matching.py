"""Patient and encounter matching (PRF-02).

A session links to a patient only when the match is certain: the MRN, name and date of birth agree, or (with no MRN
on either side) the full name and date of birth agree with exactly one patient. Anything close but not certain goes to
a person with the candidates and the reason. Nothing is linked on a guess, and no patient is created over a near match.
"""
import random
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Patient


def norm(name: str | None) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s).split())


def norm_mrn(mrn: str | None) -> str:
    return "".join(ch for ch in (mrn or "").upper() if ch.isalnum() or ch == "-")


def similar(a: str, b: str) -> bool:
    return bool(a and b) and (a == b or SequenceMatcher(None, a, b).ratio() >= 0.8)


def near_dob(a: date, b: date) -> bool:
    """Common slips: day and month swapped, or one part off."""
    if (a.day, a.month) == (b.month, b.day) and a.year == b.year:
        return True
    same = (a.year == b.year) + (a.month == b.month) + (a.day == b.day)
    return same == 2


@dataclass
class Outcome:
    status: str  # "linked", "new", "needs_review"
    patient: Patient | None = None
    method: str = ""
    candidates: list[Patient] = field(default_factory=list)


def match(db: Session, mrn: str | None, given: str, family: str, dob: date) -> Outcome:
    m, g, f = norm_mrn(mrn), norm(given), norm(family)
    if m:
        by_mrn = db.scalar(select(Patient).where(Patient.mrn == m))
        if by_mrn is not None:
            if norm(by_mrn.given_name) == g and norm(by_mrn.family_name) == f and by_mrn.date_of_birth == dob:
                return Outcome("linked", by_mrn, "MRN, name and date of birth agree")
            return Outcome("needs_review", None, "The MRN belongs to a patient whose name or date of birth is different", [by_mrn])
    pool = db.scalars(select(Patient).where(or_(Patient.date_of_birth == dob,
                                                  Patient.family_name.ilike(f"%{family.strip()[:3]}%") if family.strip() else False))).all()
    exact = [p for p in pool if norm(p.given_name) == g and norm(p.family_name) == f and p.date_of_birth == dob]
    near = [p for p in pool if p not in exact and (
        (p.date_of_birth == dob and similar(norm(p.family_name), f) and (similar(norm(p.given_name), g) or norm(p.given_name)[:1] == g[:1]))
        or (norm(p.family_name) == f and norm(p.given_name) == g and near_dob(p.date_of_birth, dob)))]
    if len(exact) == 1 and not near:
        p = exact[0]
        if m and p.mrn != m:
            return Outcome("needs_review", None, "Name and date of birth agree but the MRN is different", [p])
        return Outcome("linked", p, "Full name and date of birth agree with one patient")
    if exact or near:
        reason = ("More than one patient has this name and date of birth" if len(exact) > 1 else
                  "Name and date of birth agree, and another patient is close" if exact else
                  "A patient with a similar name or date of birth exists")
        return Outcome("needs_review", None, reason, (exact + near)[:5])
    return Outcome("new", None, "No patient with this MRN, name or date of birth")


def new_mrn(db: Session) -> str:
    while True:
        m = f"SYN-{random.randint(100000, 999999)}"
        if db.scalar(select(Patient.id).where(Patient.mrn == m)) is None:
            return m
