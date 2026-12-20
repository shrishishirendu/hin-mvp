"""Claude extractor: reads the transcript lines and returns findings, actions and a suggestion as JSON in a fixed schema.

The transcript goes to the Anthropic API, so this runs only where ANTHROPIC_API_KEY is set (synthetic data only in the MVP).
Every item must quote its source words; the pipeline drops any item whose quote is not in the line it points to.
"""
import json
import logging

from ..config import settings
from ..vocab import DEPARTMENTS, INTERACTION_TYPES
from .base import FINDING_TYPES, NOT_STATED, Item, Result, Suggestion

log = logging.getLogger(__name__)

SYSTEM = """You extract clinical context from a transcript of a recorded healthcare conversation (Australian setting).
Each transcript line has an id like s12, a speaker and its text. Work only from what was said; never add facts.

Return:
- findings: symptoms, conditions, medicines, allergies, investigations, procedures, vital signs and examination findings.
  For each, give segment_id (the line it was said in) and source_text: the exact words copied character for character
  from that line (a short span, not the whole line). text is a short clinical label (for example "amlodipine", "dyspnoea").
  Keep values and units exactly as said: if a value is said without a unit, leave unit empty and set unit_missing true.
  For medicines give dose and frequency as said. For allergies put the reaction in detail.
  negated: the speaker says it is absent ("no fever"). uncertain: hedged ("maybe", "possibly", "not sure").
  historical: in the past and not current ("pneumonia in 2019"). Items only mentioned as a hypothetical
  ("if you get a fever, come back") are not findings. A finding asked about in a question counts only if the answer
  confirms or denies it.
- actions: things someone is to do after the conversation. owner and due only when stated or plainly implied by who
  speaks ("I'll call you" is the clinician); otherwise exactly "not stated". text is a short imperative label.
- confidence for each item: 0 to 1, how sure you are that the transcript supports it as written. Use lower values
  where the transcript words look misheard (for example a medicine name that is not a real medicine).
- suggestion: the most likely department and interaction type, chosen from the lists given, with a confidence and a
  one-sentence reason.
Use an empty string for any field that does not apply."""

STR = {"type": "string"}
ITEM_FIELDS = {
    "type": STR, "text": STR, "source_text": STR, "segment_id": STR, "value": STR, "unit": STR, "unit_missing": {"type": "boolean"},
    "dose": STR, "frequency": STR, "detail": STR, "negated": {"type": "boolean"}, "uncertain": {"type": "boolean"},
    "historical": {"type": "boolean"}, "confidence": {"type": "number"},
}
ACTION_FIELDS = {"text": STR, "source_text": STR, "segment_id": STR, "owner": STR, "due": STR, "confidence": {"type": "number"}}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def schema() -> dict:
    finding = _obj({**ITEM_FIELDS, "type": {"type": "string", "enum": FINDING_TYPES}})
    suggestion = _obj({"department": {"type": "string", "enum": DEPARTMENTS},
                       "interaction_type": {"type": "string", "enum": INTERACTION_TYPES},
                       "confidence": {"type": "number"}, "reason": STR})
    return _obj({"findings": {"type": "array", "items": finding}, "actions": {"type": "array", "items": _obj(ACTION_FIELDS)},
                 "suggestion": suggestion})


def _none(v):
    return v if v not in ("", None) else None


class ClaudeExtractor:
    def __init__(self, client=None, model: str | None = None, effort: str | None = None):
        self.model = model or settings.claude_model
        self.effort = effort or settings.claude_effort
        self.name = f"claude/{self.model}"
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()
        return self._client

    def extract(self, segments: list[dict], speakers: dict[str, str], glossary) -> Result:
        lines = "\n".join(f"{s['id']} [{speakers.get(s['speaker']) or s['speaker']}] {s['text']}"
                          for s in segments if not s.get("unclear"))
        terms = ", ".join(sorted({e.term for e in glossary if e.type != "abbreviation"}))
        user = (f"Departments: {', '.join(DEPARTMENTS)}\nInteraction types: {', '.join(INTERACTION_TYPES)}\n"
                f"Known vocabulary (for spelling; terms outside it are allowed): {terms}\n\nTranscript:\n{lines}")
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema()}},
            # Server-side fallback: if a safety classifier declines, the API retries on a fallback model in the same call.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("Claude declined to extract from this transcript")
        if response.stop_reason == "max_tokens":
            raise RuntimeError("The extraction was cut off before it finished")
        text = next(b.text for b in reversed(response.content) if b.type == "text")
        data = json.loads(text)
        items = []
        for f in data.get("findings", []):
            items.append(Item(kind="finding", type=f["type"], text=f["text"], source_text=f["source_text"], segment_id=f["segment_id"],
                              confidence=float(f["confidence"]), value=_none(f["value"]), unit=_none(f["unit"]),
                              unit_missing=bool(f["unit_missing"]), dose=_none(f["dose"]), frequency=_none(f["frequency"]),
                              detail=_none(f["detail"]), negated=f["negated"], uncertain=f["uncertain"], historical=f["historical"]))
        for a in data.get("actions", []):
            items.append(Item(kind="action", type="action", text=a["text"], source_text=a["source_text"], segment_id=a["segment_id"],
                              confidence=float(a["confidence"]), owner=_none(a["owner"]) or NOT_STATED, due=_none(a["due"]) or NOT_STATED))
        sug = data.get("suggestion")
        suggestion = Suggestion(sug["department"], sug["interaction_type"], float(sug["confidence"]), sug["reason"]) if sug else None
        return Result(items=items, suggestion=suggestion)
