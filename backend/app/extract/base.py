"""What every extractor returns, and the interface the pipeline calls (CTX-01..04)."""
from dataclasses import asdict, dataclass, field
from typing import Protocol

FINDING_TYPES = ["symptom", "condition", "medicine", "allergy", "investigation", "procedure", "vital", "finding"]
NOT_STATED = "not stated"


@dataclass
class Item:
    kind: str  # "finding" or "action"
    type: str  # one of FINDING_TYPES, or "action"
    text: str  # short label in clinical words, e.g. "amlodipine" or "Home blood pressure diary"
    source_text: str  # the exact words from the transcript line
    segment_id: str
    confidence: float = 0.9
    value: str | None = None
    unit: str | None = None
    unit_missing: bool = False
    dose: str | None = None
    frequency: str | None = None
    detail: str | None = None
    negated: bool = False
    uncertain: bool = False
    historical: bool = False
    owner: str | None = None
    due: str | None = None

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class Suggestion:
    department: str
    interaction_type: str
    confidence: float
    reason: str


@dataclass
class Result:
    items: list[Item] = field(default_factory=list)
    suggestion: Suggestion | None = None


class Extractor(Protocol):
    name: str

    def extract(self, segments: list[dict], speakers: dict[str, str], glossary) -> Result: ...
