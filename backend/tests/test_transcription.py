"""TRN-01/02/04 transcripts, SPK-01 speakers, KNW-01 glossary, REC-05 withdrawal."""
import io
import math
import struct
import wave

from app.asr.pipeline import process_pending
from app.knowledge import file_glossary

from .conftest import consent_all, make_session

SR = 16_000


def voice(f0: float, seconds: float, bright: float) -> list[float]:
    """A crude synthetic 'voice': a harmonic tone. Different pitch and brightness stand in for two people."""
    out = []
    for n in range(int(seconds * SR)):
        t = n / SR
        out.append(0.3 * sum((bright ** k) * math.sin(2 * math.pi * f0 * (k + 1) * t) for k in range(8)))
    return out


def two_speaker_wav(turns: int = 4) -> bytes:
    samples = []
    for i in range(turns):
        samples += voice(110, 3.0, 0.5) if i % 2 == 0 else voice(260, 3.0, 0.85)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x)) * 32000)) for x in samples))
    return buf.getvalue()


def upload_and_transcribe(client, headers, data: bytes | None = None):
    s = consent_all(client, headers, make_session(client, headers))
    data = data or two_speaker_wav()
    base = f"/api/sessions/{s['id']}/audio"
    r = client.post(f"{base}/start", json={"source": "upload", "filename": "consult.wav", "content_type": "audio/wav",
                                            "total_bytes": len(data)}, headers=headers)
    assert r.status_code == 200, r.text
    size = r.json()["chunk_bytes"]
    chunks = [data[i:i + size] for i in range(0, len(data), size)]
    for i, c in enumerate(chunks):
        assert client.put(f"{base}/chunks/{i}", content=c, headers=headers).status_code == 200
    assert client.post(f"{base}/complete", json={"total_chunks": len(chunks)}, headers=headers).status_code == 200
    t = client.get(f"/api/sessions/{s['id']}/transcript", headers=headers).json()
    assert t["job"]["status"] == "queued" and t["transcript"] is None
    assert process_pending(client.db_factory) == 1
    return s


def test_transcript_segments_speakers_and_flags(client, clin):
    s = upload_and_transcribe(client, clin)
    assert client.get(f"/api/sessions/{s['id']}", headers=clin).json()["status"] == "ready_for_review"
    t = client.get(f"/api/sessions/{s['id']}/transcript", headers=clin).json()
    assert t["job"]["status"] == "done" and t["job"]["engine"] == "fake + basic-mfcc"
    assert abs(t["job"]["audio_seconds"] - 12.0) < 0.1
    segs = t["transcript"]["segments"]
    assert len(segs) == 4
    for seg in segs:
        assert seg["end"] > seg["start"] and seg["speaker"].startswith("S")
    # Alternating synthetic voices are told apart, labelled in order of first speech.
    assert [seg["speaker"] for seg in segs] == ["S1", "S2", "S1", "S2"]
    # TRN-02: the low-confidence word and the unclear span are flagged; the unclear guess is not shown.
    assert segs[3]["unclear"] and segs[3]["text"] == "[unclear]" and segs[3]["words"] == []
    low = [w for w in segs[1]["words"] if w["p"] < t["low_confidence"]]
    assert len(low) == 1
    assert t["transcript"]["flagged_count"] == 2
    assert t["transcript"]["glossary_version"] == file_glossary()[0]
    assert t["versions"] == [{"version": 1, "source": "asr", "created_at": t["versions"][0]["created_at"], "created_by": None, "note": None}]


def test_corrections_make_new_versions_and_keep_the_original(client, clin, admin):
    s = upload_and_transcribe(client, clin)
    url = f"/api/sessions/{s['id']}/transcript"
    r = client.put(url, json={"base_version": 1, "edits": [{"segment_id": "s3", "text": "A little on the stairs"}], "note": "listened again"}, headers=clin)
    assert r.status_code == 200, r.text
    v2 = r.json()
    assert v2["version"] == 2 and v2["flagged_count"] == 1
    assert v2["segments"][3] == {**v2["segments"][3], "text": "A little on the stairs", "edited": True, "unclear": False}
    # A stale base is refused, so two people cannot overwrite each other.
    assert client.put(url, json={"base_version": 1, "edits": [{"segment_id": "s0", "text": "x"}]}, headers=clin).status_code == 409
    v1 = client.get(url, params={"version": 1}, headers=clin).json()["transcript"]
    assert v1["segments"][3]["text"] == "[unclear]"
    latest = client.get(url, headers=clin).json()
    assert latest["latest_version"] == 2 and latest["versions"][1]["created_by"] == "clinician@hin.test"
    events = client.get("/api/audit", params={"action": "edit"}, headers=admin).json()
    edit = next(e for e in events if e["object_type"] == "transcript")
    assert edit["user_email"] == "clinician@hin.test"


def test_audit_detail_never_holds_transcript_text(client, clin, admin):
    s = upload_and_transcribe(client, clin)
    client.put(f"/api/sessions/{s['id']}/transcript", json={"base_version": 1, "edits": [{"segment_id": "s0", "text": "SECRET-WORDS"}]}, headers=clin)
    with client.db_factory() as db:
        from app.models import AuditEvent
        details = [str(e.detail) for e in db.query(AuditEvent).all()]
    assert not any("SECRET-WORDS" in d or "chest pain" in d for d in details)


def test_speaker_roles_are_assigned_by_a_clinician(client, clin, reviewer):
    s = upload_and_transcribe(client, clin)
    patient = s["participants"][1]["id"]
    url = f"/api/sessions/{s['id']}/speakers"
    assert client.put(url, json={"assignments": {"S9": patient}}, headers=clin).status_code == 422
    assert client.put(url, json={"assignments": {"S1": "not-a-participant"}}, headers=clin).status_code == 422
    r = client.put(url, json={"assignments": {"S2": patient}}, headers=clin)
    assert r.status_code == 200 and r.json() == {"S2": patient}
    assert client.get(f"/api/sessions/{s['id']}/transcript", headers=clin).json()["speakers"] == {"S2": patient}
    assert client.put(url, json={"assignments": {"S2": None}}, headers=clin).json() == {}


def test_others_cannot_read_or_edit_a_transcript(client, clin, clin2, admin):
    s = upload_and_transcribe(client, clin)
    url = f"/api/sessions/{s['id']}/transcript"
    assert client.get(url, headers=clin2).status_code == 404
    assert client.get(url, headers=admin).status_code == 403
    assert client.put(url, json={"base_version": 1, "edits": [{"segment_id": "s0", "text": "x"}]}, headers=clin2).status_code == 404


def test_failed_transcription_can_be_retried(client, clin):
    s = upload_and_transcribe(client, clin, data=b"RIFF-not-really-audio" * 10)
    t = client.get(f"/api/sessions/{s['id']}/transcript", headers=clin).json()
    assert t["job"]["status"] == "failed" and t["job"]["error"]
    assert client.get(f"/api/sessions/{s['id']}", headers=clin).json()["status"] == "processing"
    assert client.post(f"/api/sessions/{s['id']}/transcript/retry", headers=clin).status_code == 202
    assert client.get(f"/api/sessions/{s['id']}/transcript", headers=clin).json()["job"]["status"] == "queued"
    assert client.post(f"/api/sessions/{s['id']}/transcript/retry", headers=clin).status_code == 409


def test_withdrawal_deletes_audio_and_transcripts(client, clin, admin, store):
    s = upload_and_transcribe(client, clin)
    sid = s["id"]
    client.put(f"/api/sessions/{sid}/transcript", json={"base_version": 1, "edits": [{"segment_id": "s0", "text": "edited"}]}, headers=clin)
    audio_id = client.get(f"/api/sessions/{sid}/audio/status", headers=clin).json()["audio_id"]
    r = client.post(f"/api/sessions/{sid}/withdraw-consent", json={"participant_id": s["participants"][1]["id"], "method": "verbal"}, headers=clin)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "withdrawn" and out["audio"] is None
    assert out["participants"][1]["consent_status"] == "withdrawn"
    assert not (store.root / audio_id).exists()
    assert client.get(f"/api/sessions/{sid}/audio", headers=clin).status_code == 404
    t = client.get(f"/api/sessions/{sid}/transcript", headers=clin).json()
    assert t["transcript"] is None and t["versions"] == [] and t["job"] is None
    events = client.get("/api/audit", params={"action": "withdraw"}, headers=admin).json()
    assert len(events) == 1 and events[0]["object_type"] == "consent"
    deleted = client.get("/api/audit", params={"action": "delete"}, headers=admin).json()
    assert any(e["object_id"] == audio_id for e in deleted)
    # Nothing left to withdraw, and consent cannot be re-given on this session.
    assert client.post(f"/api/sessions/{sid}/withdraw-consent", json={"participant_id": s["participants"][1]["id"], "method": "verbal"}, headers=clin).status_code == 409
    assert client.put(f"/api/sessions/{sid}/participants/{s['participants'][1]['id']}/consent", json={"status": "withdrawn", "method": "verbal"}, headers=clin).status_code == 422


def test_withdrawal_during_transcription_keeps_nothing(client, clin):
    s = consent_all(client, clin, make_session(client, clin))
    data = two_speaker_wav(2)
    base = f"/api/sessions/{s['id']}/audio"
    client.post(f"{base}/start", json={"source": "upload", "filename": "c.wav", "content_type": "audio/wav", "total_bytes": len(data)}, headers=clin)
    client.put(f"{base}/chunks/0", content=data, headers=clin)
    client.post(f"{base}/complete", json={"total_chunks": 1}, headers=clin)
    client.post(f"/api/sessions/{s['id']}/withdraw-consent", json={"participant_id": s["participants"][0]["id"], "method": "verbal"}, headers=clin)
    assert process_pending(client.db_factory) == 0  # the queued job went with the session's data
    with client.db_factory() as db:
        from app.models import Transcript
        assert db.query(Transcript).count() == 0


def test_glossary_is_versioned_and_admins_can_add(client, clin, admin):
    g = client.get("/api/glossary", headers=clin).json()
    assert g["count"] >= 300 and g["version"] == file_glossary()[0]
    terms = {e["term"] for e in g["entries"]}
    assert {"furosemide", "apixaban", "ECG", "atrial fibrillation"} <= terms
    entry = {"term": "Synthetamab", "type": "medicine", "abbreviations": ["SYN"], "synonyms": []}
    assert client.post("/api/glossary", json=entry, headers=clin).status_code == 403
    r = client.post("/api/glossary", json=entry, headers=admin)
    assert r.status_code == 201 and r.json()["version"] == g["version"] + "+a1"
    assert client.post("/api/glossary", json={**entry, "term": "synthetamab"}, headers=admin).status_code == 409
    assert client.post("/api/glossary", json={**entry, "term": "X", "type": "spell"}, headers=admin).status_code == 422
    # The new version is what the next transcript records.
    s = upload_and_transcribe(client, clin)
    t = client.get(f"/api/sessions/{s['id']}/transcript", headers=clin).json()
    assert t["transcript"]["glossary_version"] == g["version"] + "+a1"
    events = client.get("/api/audit", params={"action": "create"}, headers=admin).json()
    assert any(e["object_type"] == "glossary_entry" for e in events)


def test_pretrained_speaker_model_separates_voices_when_present():
    """Runs only where the CAM++ model is available (the container image, or HIN_SPEAKER_MODEL locally)."""
    import os
    import numpy as np
    import pytest
    from app.asr.diarize import ModelEmbedder, assign_speakers
    from app.asr.engines import decode_audio
    path = os.getenv("HIN_SPEAKER_MODEL")
    if not path or not os.path.exists(path):
        pytest.skip("speaker model not installed")
    audio = decode_audio(two_speaker_wav(4))
    labels = assign_speakers(audio, [(0, 3), (3, 6), (6, 9), (9, 12)], 2, embedder=ModelEmbedder(path))
    assert labels == ["S1", "S2", "S1", "S2"]
