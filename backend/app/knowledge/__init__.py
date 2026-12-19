"""Shared medical vocabulary (KNW-01): a versioned file plus entries admins add in the app.

Transcription passes these terms to the speech engine as hints (TRN-03), and later extraction uses the same list,
so both read the same vocabulary. Each transcript stores the glossary version it was made with.
"""
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

GLOSSARY_FILE = Path(__file__).with_name("glossary_v1.psv")
TYPES = ["medicine", "abbreviation", "condition", "procedure", "test", "anatomy", "symptom", "finding"]


@dataclass(frozen=True)
class Entry:
    term: str
    type: str
    abbreviations: list[str] = field(default_factory=list)
    synonyms: list[str] = field(default_factory=list)
    source: str = "file"


def _split(v: str) -> list[str]:
    return [x.strip() for x in v.split(";") if x.strip()]


@lru_cache(maxsize=1)
def file_glossary() -> tuple[str, tuple[Entry, ...]]:
    version, entries = "0", []
    for line in GLOSSARY_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("# version:"):
            version = line.split(":", 1)[1].strip()
        if not line.strip() or line.startswith("#"):
            continue
        kind, term, abbrs, syns = line.split("|")
        entries.append(Entry(term=term.strip(), type=kind.strip(), abbreviations=_split(abbrs), synonyms=_split(syns)))
    return version, tuple(entries)


def current_version(db: Session) -> str:
    """File version, plus how many entries admins have added: 1.0.0, then 1.0.0+a1, 1.0.0+a2 ..."""
    from ..models import GlossaryEntry
    version, _ = file_glossary()
    added = db.scalar(select(func.count()).select_from(GlossaryEntry)) or 0
    return f"{version}+a{added}" if added else version


def all_entries(db: Session) -> list[Entry]:
    from ..models import GlossaryEntry
    _, base = file_glossary()
    extra = [Entry(term=g.term, type=g.type, abbreviations=list(g.abbreviations or []), synonyms=list(g.synonyms or []), source="admin")
             for g in db.scalars(select(GlossaryEntry).order_by(GlossaryEntry.id))]
    return extra + list(base)


PROMPT_TYPES = ("medicine", "condition", "procedure", "test", "abbreviation")


def prompt_terms(entries: list[Entry], max_chars: int = 700) -> list[str]:
    """Pick terms for the speech engine's prompt. Whisper reads only about 220 tokens of prompt, so this is a short list:
    admin-added terms first (they are the local ones), then medicines, conditions, procedures, tests and abbreviations."""
    ordered = [e for e in entries if e.source == "admin"]
    for t in PROMPT_TYPES:
        ordered += [e for e in entries if e.source == "file" and e.type == t]
    picked, size = [], 0
    for e in ordered:
        word = e.term
        if size + len(word) + 2 > max_chars:
            break
        picked.append(word)
        size += len(word) + 2
    return picked


def build_prompt(entries: list[Entry]) -> str:
    return "Australian clinical conversation. Vocabulary: " + ", ".join(prompt_terms(entries)) + "."
