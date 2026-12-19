"""REC-03 browser recording and REC-04 upload: chunked, resumable, encrypted at rest."""
import os

from .conftest import consent_all, make_session


def ready(client, clin):
    return consent_all(client, clin, make_session(client, clin))


def test_chunked_recording_round_trip_and_encrypted_on_disk(client, clin, store):
    s = ready(client, clin)
    base = f"/api/sessions/{s['id']}/audio"
    st = client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm;codecs=opus"}, headers=clin).json()
    parts = [os.urandom(1000) + b"SYNTHETIC-AUDIO-MARKER" for _ in range(3)]
    for i, p in enumerate(parts):
        assert client.put(f"{base}/chunks/{i}", content=p, headers=clin).status_code == 200
    on_disk = store.raw_chunk_on_disk(st["audio_id"], 0)
    assert b"SYNTHETIC-AUDIO-MARKER" not in on_disk and parts[0] not in on_disk
    r = client.post(f"{base}/complete", json={"total_chunks": 3, "duration_seconds": 12.5}, headers=clin)
    assert r.status_code == 200 and r.json()["completed"]
    got = client.get(base, headers=clin)
    assert got.status_code == 200 and got.content == b"".join(parts)
    assert got.headers["content-type"].startswith("audio/webm")
    assert client.get(f"/api/sessions/{s['id']}", headers=clin).json()["status"] == "processing"


def test_retry_and_resume_do_not_lose_audio(client, clin):
    s = ready(client, clin)
    base = f"/api/sessions/{s['id']}/audio"
    client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    client.put(f"{base}/chunks/0", content=b"first", headers=clin)
    client.put(f"{base}/chunks/0", content=b"first", headers=clin)  # retried after a dropped connection
    client.put(f"{base}/chunks/2", content=b"third", headers=clin)  # out of order
    r = client.post(f"{base}/complete", json={"total_chunks": 3}, headers=clin)
    assert r.status_code == 409 and r.json()["detail"]["missing"] == [1]
    # The page reloads: start again resumes the same capture and reports what arrived.
    st = client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin).json()
    assert st["received"] == [0, 2]
    client.put(f"{base}/chunks/1", content=b"second", headers=clin)
    assert client.post(f"{base}/complete", json={"total_chunks": 3}, headers=clin).status_code == 200
    assert client.get(base, headers=clin).content == b"firstsecondthird"


def test_cannot_add_audio_after_complete(client, clin):
    s = ready(client, clin)
    base = f"/api/sessions/{s['id']}/audio"
    client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    client.put(f"{base}/chunks/0", content=b"x", headers=clin)
    client.post(f"{base}/complete", json={"total_chunks": 1}, headers=clin)
    assert client.put(f"{base}/chunks/1", content=b"y", headers=clin).status_code == 409
    assert client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin).status_code == 409


def test_upload_accepts_wav_mp3_m4a_only(client, clin):
    for name, ct, code in [("a.wav", "audio/wav", 200), ("b.mp3", "audio/mpeg", 200), ("c.m4a", "audio/mp4", 200),
                           ("d.flac", "audio/flac", 415), ("e.wav", "video/mp4", 415), ("noext", "audio/wav", 415)]:
        s = ready(client, clin)
        r = client.post(f"/api/sessions/{s['id']}/audio/start",
                        json={"source": "upload", "filename": name, "content_type": ct, "total_bytes": 10}, headers=clin)
        assert r.status_code == code, (name, r.text)


def test_upload_limits(client, clin):
    s = ready(client, clin)
    url = f"/api/sessions/{s['id']}/audio/start"
    too_long = client.post(url, json={"source": "upload", "filename": "a.wav", "content_type": "audio/wav", "total_bytes": 10, "duration_seconds": 3601}, headers=clin)
    assert too_long.status_code == 413 and "60 minutes" in too_long.text
    too_big = client.post(url, json={"source": "upload", "filename": "a.wav", "content_type": "audio/wav", "total_bytes": 10**12}, headers=clin)
    assert too_big.status_code == 413


def test_upload_size_must_match(client, clin):
    s = ready(client, clin)
    base = f"/api/sessions/{s['id']}/audio"
    client.post(f"{base}/start", json={"source": "upload", "filename": "a.wav", "content_type": "audio/wav", "total_bytes": 10}, headers=clin)
    client.put(f"{base}/chunks/0", content=b"12345", headers=clin)
    assert client.post(f"{base}/complete", json={"total_chunks": 1}, headers=clin).status_code == 409
    client.put(f"{base}/chunks/1", content=b"67890", headers=clin)
    assert client.post(f"{base}/complete", json={"total_chunks": 2}, headers=clin).status_code == 200


def test_reviewer_can_play_but_not_record(client, clin, reviewer):
    s = consent_all(client, clin, make_session(client, clin, reviewer_email="reviewer@hin.test"))
    base = f"/api/sessions/{s['id']}/audio"
    assert client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=reviewer).status_code == 403
    client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    client.put(f"{base}/chunks/0", content=b"x", headers=clin)
    client.post(f"{base}/complete", json={"total_chunks": 1}, headers=clin)
    assert client.get(base, headers=reviewer).status_code == 200


def test_unfinished_capture_can_be_discarded_and_restarted(client, clin, store):
    s = ready(client, clin)
    base = f"/api/sessions/{s['id']}/audio"
    st = client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin).json()
    client.put(f"{base}/chunks/0", content=b"lost", headers=clin)
    assert client.delete(base, headers=clin).status_code == 204
    assert not (store.root / st["audio_id"]).exists()
    assert client.get(f"/api/sessions/{s['id']}", headers=clin).json()["status"] == "ready_to_record"
    r = client.post(f"{base}/start", json={"source": "upload", "filename": "a.mp3", "content_type": "audio/mpeg", "total_bytes": 3}, headers=clin)
    assert r.status_code == 200 and r.json()["received"] == []


def test_finished_audio_cannot_be_discarded(client, clin):
    s = ready(client, clin)
    base = f"/api/sessions/{s['id']}/audio"
    client.post(f"{base}/start", json={"source": "browser", "content_type": "audio/webm"}, headers=clin)
    client.put(f"{base}/chunks/0", content=b"x", headers=clin)
    client.post(f"{base}/complete", json={"total_chunks": 1}, headers=clin)
    assert client.delete(base, headers=clin).status_code == 409
