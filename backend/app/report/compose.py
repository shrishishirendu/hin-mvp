"""Report drafting (RPT-01, RPT-02).

The rule-based composer builds the report only from reviewed extraction items and transcript lines, so every bullet
carries the lines it came from. The Claude writer (when ANTHROPIC_API_KEY is set) writes the same sections in prose,
and its bullets are kept only when they cite real transcript lines. Either way, a section with nothing in it says
"None stated" rather than inventing content.
"""
import json
import logging
import re
import uuid

from ..config import settings
from ..extract.rules import HYPOTHETICAL

log = logging.getLogger(__name__)

SECTIONS = [
    ("summary", "Summary"),
    ("observations", "Observations and investigations"),
    ("instructions", "Instructions and follow-ups"),
    ("actions", "Actions"),
    ("unclear", "Unclear sections"),
]
NONE_STATED = "None stated"
FOLLOW_UP = re.compile(r"\b(?:review|appointment|follow[- ]?up|come back|emergency|recheck|see you)\b", re.I)


def join(words: list[str]) -> str:
    words = list(dict.fromkeys(words))
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def clock(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60}:{s % 60:02d}"


class Composer:
    name = "report-rules-v1"

    def write(self, segments: list[dict], items: list[dict], speakers: dict[str, str]) -> dict[str, list[dict]]:
        """Returns {section_key: [{text, segment_ids}]}. Items are extraction items as dicts, rejected ones already removed."""
        out: dict[str, list[dict]] = {k: [] for k, _ in SECTIONS}

        def label(i):
            return i.get("corrected_text") or i["text"]

        def add(key, text, its):
            out[key].append({"text": text, "segment_ids": list(dict.fromkeys(i["segment_id"] for i in its))})

        f = [i for i in items if i["kind"] == "finding"]
        settled = [i for i in f if i["review_status"] != "open"]
        sym = [i for i in settled if i["type"] in ("symptom", "condition") and not i["negated"] and not i["historical"]]
        sure = [i for i in sym if not i["uncertain"]]
        unsure = [i for i in sym if i["uncertain"]]
        neg = [i for i in settled if i["type"] in ("symptom", "condition", "finding") and i["negated"]]
        past = [i for i in settled if i["historical"] and not i["negated"]]
        meds = [i for i in settled if i["type"] == "medicine" and not i["negated"]]
        allergies = [i for i in settled if i["type"] == "allergy"]
        if sure:
            add("summary", f"Reports {join([label(i) for i in sure])}.", sure)
        for i in unsure:
            add("summary", f"Possible {label(i)} (said: “{i['source_text']}”), not certain.", [i])
        if neg:
            add("summary", f"No {join([label(i) for i in neg])}.", neg)
        if past:
            add("summary", f"Past history: {join([label(i) for i in past])}.", past)
        if meds:
            parts = [" ".join(x for x in (label(i), i.get("dose"), i.get("frequency")) if x) for i in meds]
            add("summary", f"Current medicines: {join(parts)}.", meds)
        for i in allergies:
            add("summary", f"Allergy: {label(i)}{f' ({i['detail']})' if i.get('detail') else ''}.", [i])

        for i in [i for i in settled if i["type"] == "vital"]:
            unit = ("" if i["unit"] in ("%", "°C") else " ") + i["unit"] if i.get("unit") else ""
            note = " (unit not stated)" if i.get("unit_missing") else ""
            add("observations", f"{label(i)} {i.get('value') or ''}{unit}{note}.".replace(" .", "."), [i])
        exam = [i for i in settled if i["type"] == "finding" and not i["negated"]]
        for i in exam:
            add("observations", f"Examination: {'possible ' if i['uncertain'] else ''}{label(i)}.", [i])
        tests = [i for i in settled if i["type"] in ("investigation", "procedure") and not i["negated"]]
        if tests:
            add("observations", f"Investigations requested: {join([label(i) for i in tests])}.", tests)

        for a in [i for i in items if i["kind"] == "action"]:
            text = label(a).rstrip(".")
            if HYPOTHETICAL.search(text) or FOLLOW_UP.search(text):
                due = f" (due: {a['due']})" if a.get("due") and a["due"] != "not stated" else ""
                add("instructions", f"{text}{due}.", [a])
            else:
                add("actions", f"{text}. Owner: {a.get('owner') or 'not stated'}. Due: {a.get('due') or 'not stated'}.", [a])

        for seg in segments:
            if seg.get("unclear"):
                who = speakers.get(seg["speaker"]) or f"Speaker {seg['speaker'][1:]}"
                out["unclear"].append({"text": f"Speech at {clock(seg['start'])} ({who}) could not be made out.", "segment_ids": [seg["id"]]})
        for i in [i for i in f if i["review_status"] == "open"]:
            add("unclear", f"To check: {i['type']} “{i['source_text']}” ({'; '.join(i.get('review_reasons') or [])}).", [i])
        return out


SYSTEM = """You write a short clinical interaction note from a recorded conversation (Australian healthcare, synthetic data).
Use only what is in the transcript and the extracted items; never add facts, diagnoses or advice.
Sections: summary, observations (vital signs, examination, investigations), instructions (advice and follow-ups given),
actions (who does what by when, owner and due only when stated, otherwise "not stated"), unclear (anything not clearly heard
or still awaiting review). Each bullet is one plain sentence and lists the transcript line ids (like s12) it is based on.
A bullet you cannot tie to at least one line must be left out. Leave a section empty if nothing in it was said."""


def schema() -> dict:
    bullet = {"type": "object", "properties": {"text": {"type": "string"}, "segment_ids": {"type": "array", "items": {"type": "string"}}},
              "required": ["text", "segment_ids"], "additionalProperties": False}
    props = {k: {"type": "array", "items": bullet} for k, _ in SECTIONS}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


class ClaudeWriter:
    def __init__(self, client=None):
        self.model = settings.claude_model
        self.name = f"claude/{self.model}"
        self._client = client

    def write(self, segments, items, speakers):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()
        lines = "\n".join(f"{s['id']} [{speakers.get(s['speaker']) or s['speaker']}] {'[unclear]' if s.get('unclear') else s['text']}"
                          for s in segments)
        brief = [{k: i.get(k) for k in ("kind", "type", "text", "corrected_text", "source_text", "segment_id", "value", "unit",
                                        "dose", "frequency", "detail", "negated", "uncertain", "historical", "owner", "due",
                                        "review_status")} for i in items]
        response = self._client.beta.messages.create(
            model=self.model, max_tokens=16000, system=SYSTEM,
            messages=[{"role": "user", "content": f"Transcript:\n{lines}\n\nExtracted items (reviewed):\n{json.dumps(brief)}"}],
            output_config={"effort": settings.claude_effort, "format": {"type": "json_schema", "schema": schema()}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError(f"Claude stopped: {response.stop_reason}")
        return json.loads(next(b.text for b in reversed(response.content) if b.type == "text"))


def build_sections(raw: dict[str, list[dict]], segments: list[dict]) -> tuple[list[dict], int]:
    """Attach sources to bullets, drop any bullet without a real line, and fill empty sections with 'None stated'."""
    starts = {s["id"]: s["start"] for s in segments}
    sections, dropped = [], 0
    for key, title in SECTIONS:
        bullets = []
        for b in raw.get(key, []):
            sources = [{"segment_id": sid, "start": starts[sid]} for sid in dict.fromkeys(b.get("segment_ids", [])) if sid in starts]
            text = (b.get("text") or "").strip()
            if not sources or not text:
                dropped += 1
                log.info("Report bullet dropped for lack of a source in section %s", key)
                continue
            bullets.append({"id": uuid.uuid4().hex[:10], "text": text, "sources": sources, "edited": False})
        sections.append({"key": key, "title": title, "bullets": bullets, "none": NONE_STATED})
    return sections, dropped
