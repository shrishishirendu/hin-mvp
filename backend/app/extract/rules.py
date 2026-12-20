"""Rule-based extractor: glossary matching with negation, uncertainty and history cues, vital signs, doses and actions.

It needs no network and gives the same answer every time, so it backs up the Claude extractor and is what the tests use.
It finds only what its rules know; anything it is unsure of goes to the review list rather than being guessed.
"""
import re
from collections import Counter

from ..vocab import DEPARTMENTS, INTERACTION_TYPES
from .base import NOT_STATED, Item, Result, Suggestion
from .numbers import NUM, fmt, parse_number

GLOSSARY_KIND = {"medicine": "medicine", "condition": "condition", "symptom": "symptom", "finding": "finding",
                 "test": "investigation", "procedure": "procedure"}

NEG_CUE = re.compile(r"\b(?:no|not|denies|denied|without|never|negative for|free of|nil)\b(?!,)|n't\b", re.I)
SCOPE_BREAK = re.compile(r"\b(?:but|however|although|though|except|maybe|possibly|perhaps|probably|sometimes|apart from)\b", re.I)
HEDGE = re.compile(r"\b(?:maybe|possibly|possible|might|perhaps|probably|query|likely|could be|questionable)\b", re.I)
DOUBT_AFTER = re.compile(r"\b(?:not sure|unsure|can't be (?:certain|sure)|cannot be (?:certain|sure)|not certain|i think)\b", re.I)
HISTORICAL = re.compile(r"\b(?:(?:19|20)\d{2}|back in|years? ago|months? ago|previously|history of|in the past|used to|"
                        r"last year|as a child|years back)\b", re.I)
HYPOTHETICAL = re.compile(r"^\W*if\b|\bif (?:you|they|he|she|it gets|there is|there's)\b|\b(?:in case|should you|unless)\b", re.I)
YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|correct|that's right|that is right|i am|i do|i did|still)\b", re.I)
NO = re.compile(r"^\W*(?:no|nope|never|none|not really)\b", re.I)
ALLERGY = re.compile(r"allerg", re.I)
REACTION = re.compile(r"\b(rash|hives|swelling|anaphylaxis|itch(?:ing|y)?|wheez(?:e|ing)|vomiting)\b", re.I)
DOSE = re.compile(rf"^[\s,]*(?:at\s+)?({NUM})\s*(mg|milligrams?|micrograms?|mcg|g|grams?|ml|millilitres?|units?|puffs?|tablets?)?\b", re.I)
FREQ = re.compile(r"\b(?:(?:once|twice|three times|four times) (?:a|per) (?:day|week)|once daily|twice daily|daily|"
                  r"every (?:morning|night|evening|day|\d+ hours)|at night|in the morning|nocte|mane|as needed|when needed|prn)\b", re.I)
UNKNOWN_MED = re.compile(rf"\b((?:[A-Za-z]+[ -])?[A-Za-z]+)\s+({NUM})\s*(mg|milligrams?|micrograms?|mcg)\b", re.I)
MED_STOP = {"taking", "take", "takes", "took", "on", "the", "of", "and", "your", "his", "her", "my", "still", "started", "start",
            "prescribed", "give", "giving", "use", "using", "with", "a", "some", "you're", "are", "is", "be", "to", "at", "dose"}

VITALS = [
    ("Blood pressure", re.compile(rf"\b(?:blood pressure|BP)\b[^.?!]*?\b({NUM})\s*(?:/|over)\s*({NUM})(\s*(?:mm ?Hg|millimetres of mercury))?", re.I)),
    ("Blood pressure (unclear)", re.compile(rf"\b(?:blood pressure|BP)\b[^.?!]*?\b({NUM}(?:\s+\w+){{1,2}}?\s+over\s+{NUM})()", re.I)),
    ("Temperature", re.compile(rf"\b(?:temperature|temp)\b[^.?!]*?\b({NUM})(\s*(?:degrees(?: celsius| C)?|°\s*C?))?", re.I)),
    ("Oxygen saturation", re.compile(rf"\b(?:oxygen saturations?|O2 sats?|sats|saturations?|SpO2)\b[^.?!]*?\b({NUM})(\s*(?:%|percent|per cent))?", re.I)),
    ("Heart rate", re.compile(rf"\b(?:heart rate|pulse)\b[^.?!]*?\b({NUM})(\s*(?:beats (?:per|a) minute|bpm))?", re.I)),
    ("Respiratory rate", re.compile(rf"\b(?:respiratory rate|resp rate)\b[^.?!]*?\b({NUM})(\s*(?:breaths (?:per|a) minute))?", re.I)),
]

ACTION_PATIENT = re.compile(r"\b(?:i'd like you to|i would like you to|can you|could you|please|you should|you need to|"
                            r"make sure you|come back|go to the|bring|keep a|book in)\b", re.I)
ACTION_SELF = re.compile(r"\b(?:i'll|i will|we'll|we will|i'm going to|i am going to)\b", re.I)
ACTION_JOINT = re.compile(r"\blet's\b", re.I)
ACTION_LEAD = re.compile(r"^(?:okay,?\s*|so,?\s*|and\s+|right,?\s*)*(?:given [^,]*,\s*)?(?:i'd like you to|i would like you to|"
                         r"can you|could you|please|you should|you need to|make sure you|let's|i'll|i will|we'll|we will|"
                         r"i'm going to|i am going to)\s+", re.I)
DUE = re.compile(rf"\b(?:(today|tomorrow|this week|next week|this month|next month|by the end of the week)|"
                 rf"(?:in|within|for|after) (?:the next )?({NUM}) (days?|weeks?|months?))\b", re.I)
PRONOUN = re.compile(r"\b(?:them|those|these|it)\b", re.I)

DEPT_CUES = {
    "Cardiology": r"cardio|echo|ecg|palpitation|heart failure|atrial|angina|stent",
    "Oncology": r"chemo|tumou?r|cancer|oncolog|metasta",
    "Radiation oncology": r"radiotherapy|radiation therapy|fractions",
    "Radiology": r"\bct\b|mri|ultrasound|radiologist|scan report|imaging",
    "Pathology": r"\blab\b|pathology|haemoglobin|potassium|sodium|critical result|specimen",
    "Emergency": r"triage|ambulance|resus",
    "Paediatrics": r"\bbaby\b|\bchild\b|your son|your daughter|immunisation",
    "Nursing (ward)": r"handover|\bobs\b|\bbed \d+|shift|ward",
    "General practice": r"\bgp\b|front desk|have a seat|what brings you|book a review|repeat prescription|next appointment",
}
TYPE_CUES = {
    "Nurse handover": r"handover|\bbed \d+|shift|overnight",
    "Pathology communication": r"\blab\b|critical result|calling (?:from|about) (?:the )?(?:lab|pathology)",
    "Radiology discussion": r"radiologist|scan report|\bct\b|mri|imaging",
    "Multidisciplinary team meeting": r"\bmdt\b|team meeting|tumour board",
    "Specialist appointment": r"referred you|your gp sent|specialist",
    "Doctor-patient consultation": r"what brings you|have a seat|how are you feeling|doctor",
}


def _sentences(text: str) -> list[tuple[int, str]]:
    out, pos = [], 0
    for part in re.split(r"(?<=[.?!])\s+", text):
        start = text.find(part, pos)
        if part.strip():
            out.append((start, part))
        pos = start + len(part)
    return out


def utterances(segments: list[dict]) -> list[dict]:
    """Speech engines cut lines mid-sentence ("I'd like you to have a chest x-ray" / "and a full blood count and CRP.").
    Consecutive lines from one speaker are read together until a sentence ends; items still point at a single line."""
    out: list[dict] = []
    for seg in segments:
        if seg.get("unclear"):
            out.append(None)
            continue
        last = out[-1] if out else None
        if last and last["speaker"] == seg["speaker"] and not re.search(r"[.?!]\W*$", last["text"]):
            start = len(last["text"]) + 1
            last["text"] += " " + seg["text"]
        else:
            last, start = {"id": seg["id"], "speaker": seg["speaker"], "text": seg["text"], "parts": []}, 0
            out.append(last)
        last["parts"].append((start, start + len(seg["text"]), seg["id"]))
    return [u for u in out if u is not None]


def place(item: Item, utt: dict, offset: int) -> Item | None:
    """Point an item found in a joined utterance at the one line its quote starts in, trimming the quote to that line."""
    at = utt["text"].find(item.source_text, offset)
    if at < 0:
        at = utt["text"].find(item.source_text)
    if at < 0:
        return None
    for start, end, seg_id in utt["parts"]:
        if start <= at < end:
            item.segment_id = seg_id
            item.source_text = utt["text"][at:min(at + len(item.source_text), end)].strip(" ,")
            return item
    return None


class Index:
    """Longest-first phrase matcher over the glossary. Terms and synonyms match in any case; abbreviations only as written."""

    def __init__(self, entries):
        self.lookup: dict[str, tuple[str, str]] = {}
        self.abbr: dict[str, tuple[str, str]] = {}
        self.known: set[str] = set()
        for e in entries:
            kind = GLOSSARY_KIND.get(e.type)
            names = [e.term, *e.synonyms]
            self.known.update(n.lower() for n in names + e.abbreviations)
            if kind is None:
                continue
            for n in names:
                self.lookup.setdefault(n.lower(), (e.term, kind))
            for a in e.abbreviations:
                self.abbr.setdefault(a, (e.term, kind))
        def alt(words):
            return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        self.ci = re.compile(rf"(?<![\w-])(?:{alt(self.lookup)})(?![\w-])", re.I)
        self.cs = re.compile(rf"(?<![\w-])(?:{alt(self.abbr)})(?![\w-])") if self.abbr else None

    def find(self, text: str) -> list[tuple[int, int, str, str]]:
        hits = [(m.start(), m.end(), *self.lookup[m.group(0).lower()]) for m in self.ci.finditer(text)]
        if self.cs:
            hits += [(m.start(), m.end(), *self.abbr[m.group(0)]) for m in self.cs.finditer(text)]
        hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
        out, end = [], -1
        for h in hits:
            if h[0] >= end:
                out.append(h)
                end = h[1]
        return out

    def is_known(self, phrase: str) -> bool:
        return phrase.lower() in self.known


def _negated(sentence: str, start: int) -> bool:
    before = sentence[max(0, start - 45):start]
    cues = list(NEG_CUE.finditer(before))
    if not cues:
        return False
    return not SCOPE_BREAK.search(before[cues[-1].end():])


def guess_roles(segments: list[dict], speakers: dict[str, str]) -> dict[str, str]:
    """Speaker label -> role. Uses the clinician's mapping where set; otherwise the label that asks the most questions
    is taken to be the clinician. A guess only decides an action's owner, which the clinician confirms."""
    labels = list(dict.fromkeys(s["speaker"] for s in segments))
    roles = {k: v for k, v in speakers.items() if v}
    unknown = [lab for lab in labels if lab not in roles]
    if unknown and "Clinician" not in roles.values():
        asks = Counter()
        for s in segments:
            asks[s["speaker"]] += s["text"].count("?") + len(re.findall(r"\b(?:let me|i'd like you|your blood|i'll)\b", s["text"], re.I))
        top = max(unknown, key=lambda lab: asks[lab])
        roles[top] = "Clinician"
        unknown.remove(top)
    if len(unknown) == 1 and "Patient" not in roles.values():
        roles[unknown[0]] = "Patient"
    return roles


def suggest(segments: list[dict]) -> Suggestion | None:
    text = " ".join(s["text"] for s in segments).lower()
    def best(cues: dict[str, str], allowed: list[str]):
        scores = {k: len(re.findall(v, text)) for k, v in cues.items() if k in allowed}
        top = max(scores, key=scores.get)
        total = sum(scores.values())
        return top, scores[top], total
    dept, d_hits, d_total = best(DEPT_CUES, DEPARTMENTS)
    kind, k_hits, k_total = best(TYPE_CUES, INTERACTION_TYPES)
    if d_hits == 0 or k_hits == 0:
        return None
    conf = round(min(0.9, 0.4 + 0.5 * (d_hits / (d_total + 1)) * 0.5 + 0.5 * (k_hits / (k_total + 1)) * 0.5), 2)
    return Suggestion(department=dept, interaction_type=kind, confidence=conf,
                      reason=f"{d_hits} {dept.lower()} cue(s) and {k_hits} cue(s) for a {kind.lower()} in the conversation")


class RuleExtractor:
    name = "rules-v1"

    def extract(self, segments: list[dict], speakers: dict[str, str], glossary) -> Result:
        index = Index(glossary)
        roles = guess_roles(segments, speakers)
        items: list[Item] = []
        from_questions: list[Item] = []
        recent_tests: list[tuple[int, str]] = []
        utts = utterances(segments)
        for i, seg in enumerate(utts):
            text = seg["text"]
            nxt = utts[i + 1] if i + 1 < len(utts) else None
            prev = utts[i - 1]["text"] if i else ""
            allergy_ctx = bool(ALLERGY.search(text) or ALLERGY.search(prev))
            reactions = [m.group(1).lower() for m in REACTION.finditer(text)] if allergy_ctx else []
            for start, sent in _sentences(text):
                question = sent.rstrip().endswith("?")
                answer = None
                if question and nxt is not None:
                    answer = "yes" if YES.search(nxt["text"]) else "no" if NO.search(nxt["text"]) else None
                hypothetical = bool(HYPOTHETICAL.search(sent))
                uncertain = None  # decided per item: a hedge just before it, or doubt voiced after it
                historical = bool(HISTORICAL.search(sent))
                if not hypothetical and (not question or answer):
                    hits = [place(h, seg, start) for h in self._findings(index, seg, sent, start, allergy_ctx, reactions, uncertain, historical)]
                    for hit in [h for h in hits if h]:
                        if question and answer == "no":
                            hit.negated = True
                        (from_questions if question else items).append(hit)
                        if hit.type == "investigation":
                            recent_tests.append((i, hit.text))
                action = self._action(seg, sent, start, roles, [t for j, t in recent_tests if i - j <= 5])
                if action and place(action, seg, start):
                    items.append(action)
        # An answer outranks the question it answers: keep a question's item only when no answer gave the same one.
        said = {(it.type, it.text.lower()) for it in items}
        items += [it for it in from_questions if (it.type, it.text.lower()) not in said]
        seen, out = set(), []
        for it in sorted(items, key=lambda it: (int(it.segment_id[1:]) if it.segment_id[1:].isdigit() else 0)):
            key = (it.kind, it.type, it.text.lower(), it.negated, it.value)
            if it.kind == "finding" and key in seen:
                continue
            seen.add(key)
            out.append(it)
        return Result(items=out, suggestion=suggest(segments))

    def _findings(self, index: Index, seg, sent, offset, allergy_ctx, reactions, uncertain, historical):
        out = []
        for s, e, term, kind in index.find(sent):
            said = sent[s:e]
            if allergy_ctx and kind == "symptom" and said.lower() in reactions:
                continue
            negated = _negated(sent, s)
            hedge = HEDGE.search(sent[max(0, s - 40):s])
            uncertain = bool(hedge and not NEG_CUE.search(sent[max(0, s - 40):s][hedge.end():])) or \
                (not negated and bool(DOUBT_AFTER.search(sent[e:])))
            it = Item(kind="finding", type=kind, text=term, source_text=said, segment_id=seg["id"],
                      negated=negated, uncertain=uncertain, historical=historical)
            if kind == "medicine":
                if allergy_ctx:
                    it.type = "allergy"
                    it.detail = f"reaction: {', '.join(dict.fromkeys(reactions))}" if reactions else None
                else:
                    m = DOSE.match(sent[e:])
                    if m and parse_number(m.group(1)) is not None:
                        amount = fmt(parse_number(m.group(1)))
                        it.dose = f"{amount} {m.group(2)}" if m.group(2) else amount
                        it.unit_missing = not m.group(2)
                        it.source_text = sent[s:e + m.end()].rstrip(" ,")
                    f = FREQ.search(sent)
                    it.frequency = f.group(0) if f else None
            out.append(it)
        known_spans = [(s, e) for s, e, *_ in index.find(sent)]
        for m in UNKNOWN_MED.finditer(sent):
            words = m.group(1).split()
            while words and words[0].lower() in MED_STOP:
                words.pop(0)
            name = " ".join(words)
            if not name or index.is_known(name) or any(s <= m.start(1) + m.group(1).find(name) < e for s, e in known_spans):
                continue
            amount = parse_number(m.group(2))
            if amount is None:
                continue
            src_start = m.start(1) + m.group(1).find(name)
            out.append(Item(kind="finding", type="medicine", text=name, source_text=sent[src_start:m.end()], segment_id=seg["id"],
                            confidence=0.5, dose=f"{fmt(amount)} {m.group(3)}", detail="name not in the glossary"))
        found = set()
        for label, rx in VITALS:
            for m in rx.finditer(sent):
                if label.endswith("(unclear)"):
                    if "Blood pressure" in found:
                        continue
                    # The numbers around "over" did not read cleanly ("140 to over 88"): keep the words as said, for review.
                    out.append(Item(kind="finding", type="vital", text="Blood pressure", source_text=m.group(0), segment_id=seg["id"],
                                    value=m.group(1), unit_missing=True, confidence=0.4, detail="value not clearly heard"))
                    continue
                nums = [parse_number(g) for g in m.groups()[:-1]]
                if any(n is None for n in nums):
                    continue
                found.add(label)
                unit = (m.groups()[-1] or "").strip() or None
                out.append(Item(kind="finding", type="vital", text=label, source_text=m.group(0), segment_id=seg["id"],
                                value="/".join(fmt(n) for n in nums), unit=unit, unit_missing=unit is None))
        return out

    def _action(self, seg, sent, offset, roles, recent_tests) -> Item | None:
        cue = ACTION_SELF.search(sent) or ACTION_JOINT.search(sent) or ACTION_PATIENT.search(sent)
        if ACTION_SELF.search(sent):
            owner = roles.get(seg["speaker"], NOT_STATED)
        elif ACTION_JOINT.search(sent):
            owner = NOT_STATED
        elif ACTION_PATIENT.search(sent):
            speaker_role = roles.get(seg["speaker"])
            others = [r for lab, r in roles.items() if lab != seg["speaker"]]
            owner = others[0] if speaker_role and len(others) == 1 else ("Patient" if speaker_role == "Clinician" else NOT_STATED)
        else:
            return None
        label = ACTION_LEAD.sub("", sent.strip()).rstrip(" .?!")
        label = re.sub(r"^(?:given [^,]*,\s*)", "", label, flags=re.I)
        if PRONOUN.search(label) and recent_tests:
            label += f" ({', '.join(dict.fromkeys(recent_tests))})"
        label = label[:1].upper() + label[1:]
        due = NOT_STATED
        m = DUE.search(sent)
        if m:
            if m.group(1):
                due = m.group(1).lower()
            elif parse_number(m.group(2)) is not None:
                due = f"{fmt(parse_number(m.group(2)))} {m.group(3).lower()}"
        # Quote from the words that make it an action ("I'd like you to ..."), so it links to the line where they were said.
        quote = sent[sent.rfind(" ", 0, cue.start()) + 1 if HYPOTHETICAL.search(sent[:cue.start()]) is None else 0:].strip()
        return Item(kind="action", type="action", text=label[:300], source_text=quote, segment_id=seg["id"],
                    confidence=0.8, owner=owner, due=due)
