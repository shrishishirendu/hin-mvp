"""CTX-01..05 clinical context: findings with flags, actions, suggestion, review list, staleness."""
import json

from app.asr.pipeline import process_pending as transcribe_pending
from app.extract import pipeline as extraction
from app.extract.base import Item, Result
from app.extract.claude import ClaudeExtractor
from app.extract.rules import RuleExtractor
from app.models import Transcript

from .conftest import consent_all, make_session
from .test_transcription import two_speaker_wav

# The synthetic GP consult as speech to text tends to write it: digits, one misheard medicine name.
GP = [
    ("S1", "Good morning Theo, come in and have a seat. What brings you in today?"),
    ("S2", "Morning doctor. I've had this cough for about three weeks now and it just isn't going away."),
    ("S1", "Three weeks. Is it a dry cough, or are you bringing anything up?"),
    ("S2", "Mostly dry. Sometimes a bit of clear phlegm in the mornings."),
    ("S1", "Any fever, night sweats or weight loss?"),
    ("S2", "No fever, no night sweats. My weight's been the same."),
    ("S1", "Any chest pain or shortness of breath?"),
    ("S2", "No chest pain. Maybe a little short of breath when I climb stairs, but I'm not sure if that's new."),
    ("S1", "Okay. You had pneumonia back in 2019, didn't you?"),
    ("S2", "Yes, I was in hospital for a few days that winter."),
    ("S1", "And you're still taking amlody pine 5 milligrams once a day for your blood pressure?"),
    ("S2", "Yes, every morning."),
    ("S1", "Any allergies to medicines?"),
    ("S2", "Penicillin. I get a rash."),
    ("S1", "Right. Let me check you over. Your blood pressure today is 142 over 88. Temperature is 36.9. Oxygen saturation 97%."),
    ("S1", "Your chest sounds mostly clear, possibly a few crackles at the right base, but I can't be certain."),
    ("S1", "Given how long it's been, I'd like you to have a chest X-ray, and a full blood count and CRP."),
    ("S2", "Sure. Where do I go for those?"),
    ("S1", "The front desk will give you the forms. Please get them done this week. I'll call you with the results."),
    ("S1", "Your blood pressure is a little high today. Can you keep a home blood pressure diary for two weeks and bring it to your next appointment?"),
    ("S2", "Okay, I can do that."),
    ("S1", "Let's book a review in two weeks. If you get a fever, chest pain or you're coughing up blood, come back sooner or go to the emergency department."),
    ("S2", "Got it. Thanks doctor."),
]


def transcribed(client, headers, **overrides):
    s = consent_all(client, headers, make_session(client, headers, **overrides))
    data = two_speaker_wav()
    base = f"/api/sessions/{s['id']}/audio"
    r = client.post(f"{base}/start", json={"source": "upload", "filename": "c.wav", "content_type": "audio/wav", "total_bytes": len(data)}, headers=headers)
    size = r.json()["chunk_bytes"]
    chunks = [data[i:i + size] for i in range(0, len(data), size)]
    for i, c in enumerate(chunks):
        client.put(f"{base}/chunks/{i}", content=c, headers=headers)
    client.post(f"{base}/complete", json={"total_chunks": len(chunks)}, headers=headers)
    assert transcribe_pending(client.db_factory) == 1
    return s


def with_gp_transcript(client, s):
    """Swap the fake engine's lines for the GP consult before extraction runs."""
    with client.db_factory() as db:
        t = db.query(Transcript).filter_by(session_id=s["id"], version=1).one()
        t.segments = [{"id": f"s{i}", "start": 3.0 * i, "end": 3.0 * i + 3, "speaker": spk, "text": text, "unclear": False,
                       "edited": False, "words": [{"text": " " + w, "start": 0, "end": 0, "p": 0.95} for w in text.split()]}
                      for i, (spk, text) in enumerate(GP)]
        db.commit()


def run_extraction(client) -> int:
    return extraction.process_pending(client.db_factory)


def find(items, text, **kw):
    hits = [i for i in items if i["text"] == text and all(i[k] == v for k, v in kw.items())]
    assert hits, f"no {text} {kw} in {[(i['text'], i['negated'], i['uncertain']) for i in items]}"
    return hits[0]


def test_extraction_runs_after_transcription_and_is_grounded(client, clin):
    s = transcribed(client, clin)
    url = f"/api/sessions/{s['id']}/extraction"
    assert client.get(url, headers=clin).json()["job"]["status"] == "queued"
    assert run_extraction(client) == 1
    x = client.get(url, headers=clin).json()
    assert x["job"]["status"] == "done" and x["extraction"]["engine"] == "rules-v1" and not x["extraction"]["stale"]
    pain = find(x["findings"], "chest pain")
    assert pain["segment_id"] == "s1" and pain["source_text"] == "chest pain"
    # The speech engine was unsure of "chest" (p=0.3), so the item is sent for review with that reason.
    assert pain["confidence"] == 0.3 and pain["review_status"] == "open" and pain["review_reasons"] == ["low confidence (0.30)"]
    assert x["open_review"] >= 1


def test_gp_consult_findings_flags_actions_and_suggestion(client, clin):
    s = transcribed(client, clin)
    with_gp_transcript(client, s)
    run_extraction(client)
    x = client.get(f"/api/sessions/{s['id']}/extraction", headers=clin).json()
    f, a = x["findings"], x["actions"]
    with client.db_factory() as db:
        lines = {seg["id"]: seg["text"] for seg in db.query(Transcript).filter_by(session_id=s["id"]).one().segments}
    for item in f + a:  # every item quotes the line it links to
        assert item["source_text"] in lines[item["segment_id"]]

    assert not find(f, "cough")["negated"]
    for neg in ("fever", "night sweats", "weight loss", "chest pain"):
        assert find(f, neg, negated=True)
    assert not any(i["text"] == "fever" and not i["negated"] for i in f)  # "if you get a fever" is not a finding
    sob = find(f, "dyspnoea")
    assert sob["uncertain"] and not sob["negated"] and sob["source_text"] == "short of breath"
    assert find(f, "pneumonia")["historical"]
    pen = find(f, "penicillin")
    assert pen["type"] == "allergy" and pen["detail"] == "reaction: rash"
    bp, temp, sats = find(f, "Blood pressure"), find(f, "Temperature"), find(f, "Oxygen saturation")
    assert (bp["value"], bp["unit"], bp["unit_missing"]) == ("142/88", None, True)
    assert (temp["value"], temp["unit_missing"]) == ("36.9", True)
    assert (sats["value"], sats["unit"], sats["unit_missing"]) == ("97", "%", False)
    assert find(f, "crackles")["uncertain"]
    assert {i["text"] for i in f if i["type"] == "investigation"} == {"chest X-ray", "full blood count", "C-reactive protein"}
    # The misheard medicine is kept as said, with its dose, and goes to the review list.
    med = find(f, "amlody pine")
    assert med["dose"] == "5 milligrams" and med["in_glossary"] is False and med["review_status"] == "open"
    assert "not in the glossary" in med["review_reasons"]

    by_due = {(i["owner"], i["due"]) for i in a}
    assert ("Patient", "this week") in by_due and ("Clinician", "not stated") in by_due
    assert ("Patient", "2 weeks") in by_due and ("not stated", "2 weeks") in by_due
    assert all(i["owner"] and i["due"] for i in a)
    assert x["suggestion"]["department"] == "General practice"
    assert x["suggestion"]["interaction_type"] == "Doctor-patient consultation" and x["suggestion"]["decided"] is None


def test_review_list_actions_and_audit_without_content(client, clin, admin):
    s = transcribed(client, clin)
    with_gp_transcript(client, s)
    run_extraction(client)
    url = f"/api/sessions/{s['id']}/extraction"
    x = client.get(url, headers=clin).json()
    med = find(x["findings"], "amlody pine")
    before = x["open_review"]
    with client.db_factory() as db:
        assert extraction.open_review_count(db, s["id"]) == before > 0
    assert client.post(f"{url}/items/{med['id']}/review", json={"decision": "correct"}, headers=clin).status_code == 422
    r = client.post(f"{url}/items/{med['id']}/review", json={"decision": "correct", "text": "amlodipine"}, headers=clin)
    assert r.status_code == 200
    m = find(r.json()["findings"], "amlody pine")
    assert m["review_status"] == "corrected" and m["corrected_text"] == "amlodipine" and m["reviewed_by"] == "clinician@hin.test"
    assert r.json()["open_review"] == before - 1
    cough = find(x["findings"], "cough")
    assert client.post(f"{url}/items/{cough['id']}/review", json={"decision": "confirm"}, headers=clin).status_code == 409

    action = next(i for i in x["actions"] if i["due"] == "this week")
    r = client.patch(f"{url}/items/{action['id']}", json={"owner": "Patient (Theo)", "due": "by Friday"}, headers=clin)
    assert r.status_code == 200
    edited = next(i for i in r.json()["actions"] if i["id"] == action["id"])
    assert edited["owner"] == "Patient (Theo)" and edited["due"] == "by Friday" and edited["edited"]
    r = client.post(f"{url}/items/{action['id']}/confirm", json={"confirmed": True}, headers=clin)
    assert next(i for i in r.json()["actions"] if i["id"] == action["id"])["confirmed"]
    assert client.patch(f"{url}/items/{med['id']}", json={"due": "x"}, headers=clin).status_code == 422

    events = client.get("/api/audit", params={"object_type": "clinical_item"}, headers=admin).json()
    assert len(events) >= 3
    blob = json.dumps(events)
    assert "amlodipine" not in blob and "Theo" not in blob and "Friday" not in blob
    assert client.get(url, headers=admin).status_code == 403


def test_transcript_edit_marks_extraction_stale_and_rerun_keeps_decisions(client, clin):
    s = transcribed(client, clin)
    with_gp_transcript(client, s)
    run_extraction(client)
    url = f"/api/sessions/{s['id']}/extraction"
    x = client.get(url, headers=clin).json()
    med = find(x["findings"], "amlody pine")
    client.post(f"{url}/items/{med['id']}/review", json={"decision": "reject"}, headers=clin)
    client.put(f"/api/sessions/{s['id']}/transcript", json={"base_version": 1, "edits": [{"segment_id": "s1", "text": GP[1][1] + " It's worse at night."}]}, headers=clin)
    x = client.get(url, headers=clin).json()
    assert x["extraction"]["stale"] and x["latest_transcript_version"] == 2
    r = client.post(f"{url}/run", headers=clin)
    assert r.status_code == 202 and r.json()["transcript_version"] == 2
    assert client.post(f"{url}/run", headers=clin).status_code == 409  # one at a time
    # While it runs, the previous result stays on screen.
    assert client.get(url, headers=clin).json()["extraction"]["transcript_version"] == 1
    run_extraction(client)
    x = client.get(url, headers=clin).json()
    assert x["extraction"]["transcript_version"] == 2 and not x["extraction"]["stale"]
    assert find(x["findings"], "amlody pine")["review_status"] == "rejected"


def test_suggestion_is_accepted_only_by_a_clinician_and_metadata_wins_by_default(client, clin, reviewer, admin):
    s = transcribed(client, clin, department="Emergency", interaction_type="Referral discussion", reviewer_email="reviewer@hin.test")
    with_gp_transcript(client, s)
    run_extraction(client)
    url = f"/api/sessions/{s['id']}/extraction"
    x = client.get(url, headers=reviewer).json()
    assert x["metadata"] == {"department": "Emergency", "interaction_type": "Referral discussion"}
    assert client.post(f"{url}/suggestion", json={"decision": "accept"}, headers=reviewer).status_code == 403
    r = client.post(f"{url}/suggestion", json={"decision": "accept"}, headers=clin)
    assert r.status_code == 200
    assert r.json()["metadata"] == {"department": "General practice", "interaction_type": "Doctor-patient consultation"}
    assert r.json()["suggestion"]["decided"] == "accepted"
    assert client.get(f"/api/sessions/{s['id']}", headers=clin).json()["department"] == "General practice"
    ev = client.get("/api/audit", params={"object_type": "session_metadata"}, headers=admin).json()
    assert ev[0]["detail"]["from"]["department"] == "Emergency"
    # Reviewers resolve the review list too.
    med = find(x["findings"], "amlody pine")
    assert client.post(f"{url}/items/{med['id']}/review", json={"decision": "confirm"}, headers=reviewer).status_code == 200


class Stub:
    name = "stub"

    def __init__(self, items=None, fail=False):
        self.items, self.fail = items or [], fail

    def extract(self, segments, speakers, glossary):
        if self.fail:
            raise ConnectionError("no network")
        return Result(items=self.items)


def test_items_that_do_not_quote_their_line_are_dropped(client, clin):
    s = transcribed(client, clin)
    extraction.set_extractor(Stub([
        Item(kind="finding", type="symptom", text="chest pain", source_text="CHEST  pain", segment_id="s1"),
        Item(kind="finding", type="condition", text="myocardial infarction", source_text="heart attack", segment_id="s1"),
        Item(kind="finding", type="symptom", text="chest pain", source_text="chest pain", segment_id="s99"),
        Item(kind="finding", type="symptom", text="anything", source_text="unclear", segment_id="s3"),
    ]))
    run_extraction(client)
    x = client.get(f"/api/sessions/{s['id']}/extraction", headers=clin).json()
    assert [i["source_text"] for i in x["findings"]] == ["chest pain"]  # case and spacing taken from the line itself
    assert x["extraction"]["dropped"] == 3


def test_claude_failure_falls_back_to_rules(client, clin):
    s = transcribed(client, clin)
    extraction.set_extractor(Stub(fail=True))
    run_extraction(client)
    x = client.get(f"/api/sessions/{s['id']}/extraction", headers=clin).json()
    assert x["job"]["status"] == "done" and x["extraction"]["engine"].startswith("rules-v1 (Claude unavailable")
    assert find(x["findings"], "chest pain")


def test_withdrawal_removes_extractions(client, clin):
    s = transcribed(client, clin)
    run_extraction(client)
    r = client.post(f"/api/sessions/{s['id']}/withdraw-consent", json={"participant_id": s["participants"][1]["id"], "method": "verbal"}, headers=clin)
    assert r.status_code == 200
    x = client.get(f"/api/sessions/{s['id']}/extraction", headers=clin).json()
    assert x["job"] is None and x["findings"] == []


class FakeBlock:
    def __init__(self, text):
        self.type, self.text = "text", text


class FakeClient:
    def __init__(self, payload, stop="end_turn"):
        self.payload, self.stop, self.calls = payload, stop, []
        self.beta = self
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return type("R", (), {"stop_reason": self.stop, "content": [FakeBlock(json.dumps(self.payload))]})()


def test_claude_extractor_request_and_parsing():
    blank = {"value": "", "unit": "", "unit_missing": False, "dose": "", "frequency": "", "detail": "", "negated": False,
             "uncertain": False, "historical": False}
    payload = {
        "findings": [{**blank, "type": "medicine", "text": "amlodipine", "source_text": "amlodipine 5 mg", "segment_id": "s0",
                      "dose": "5 mg", "confidence": 0.9}],
        "actions": [{"text": "Review in two weeks", "source_text": "review in two weeks", "segment_id": "s1", "owner": "",
                     "due": "2 weeks", "confidence": 0.8}],
        "suggestion": {"department": "General practice", "interaction_type": "Doctor-patient consultation", "confidence": 0.7, "reason": "GP"},
    }
    client = FakeClient(payload)
    segs = [{"id": "s0", "speaker": "S1", "text": "You take amlodipine 5 mg."}, {"id": "s1", "speaker": "S1", "text": "Let's do a review in two weeks."}]
    r = ClaudeExtractor(client=client, model="claude-opus-5-5", effort="medium").extract(segs, {"S1": "Clinician"}, [])
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in call["betas"]
    assert call["output_config"]["format"]["type"] == "json_schema" and call["output_config"]["effort"] == "medium"
    assert "s0 [Clinician] You take amlodipine 5 mg." in call["messages"][0]["content"]
    assert r.items[0].dose == "5 mg" and r.items[0].unit is None
    assert r.items[1].owner == "not stated" and r.items[1].due == "2 weeks"
    assert r.suggestion.department == "General practice"
    refused = FakeClient(payload, stop="refusal")
    try:
        ClaudeExtractor(client=refused).extract(segs, {}, [])
        raise AssertionError("expected a refusal error")
    except RuntimeError as e:
        assert "declined" in str(e)


def test_rule_extractor_reads_spoken_numbers():
    segs = [{"id": "s0", "speaker": "S1", "text": "Your blood pressure is one hundred and forty-two over eighty-eight and your temperature thirty-six point nine degrees."}]
    from app.knowledge import file_glossary
    r = RuleExtractor().extract(segs, {}, list(file_glossary()[1]))
    vals = {i.text: (i.value, i.unit) for i in r.items}
    assert vals["Blood pressure"] == ("142/88", None) and vals["Temperature"] == ("36.9", "degrees")


def test_real_speech_engine_output_of_the_sample_consult():
    """What faster-whisper base.en made of the sample consult on staging: lines cut mid-sentence and misheard numbers."""
    from pathlib import Path
    from app.knowledge import file_glossary
    rows = Path(__file__).with_name("fixtures").joinpath("gp_visit_whisper_base_en.psv").read_text().splitlines()
    segs = [{"id": f"s{i}", "speaker": r.split("|")[0], "text": r.split("|", 1)[1], "unclear": False} for i, r in enumerate(rows)]
    items = RuleExtractor().extract(segs, {}, list(file_glossary()[1])).items
    for it in items:
        assert it.source_text in segs[int(it.segment_id[1:])]["text"]
    got = {(it.text, it.negated, it.uncertain) for it in items if it.kind == "finding"}
    assert ("chest pain", True, False) in got and ("dyspnoea", False, True) in got
    bp = next(it for it in items if it.text == "Blood pressure")
    assert bp.value == "140 to over 88" and bp.confidence < 0.7  # misheard, so it goes for review rather than being guessed
    # "I'd like you to have a chest x-ray" / "and a full blood count and CRP." are read as one sentence.
    first = next(it for it in items if it.kind == "action")
    assert first.text == "Have a chest x-ray and a full blood count and CRP" and first.segment_id == "s23"
    them = next(it for it in items if it.due == "this week")
    assert "full blood count" in them.text and them.owner == "Patient"
