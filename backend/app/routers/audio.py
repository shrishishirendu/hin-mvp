"""Chunked, resumable, encrypted audio capture (REC-03 browser recording, REC-04 upload)."""
import os

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from .. import audit
from ..asr.pipeline import enqueue
from ..access import get_session_for, require_clinician_owner_or_member
from ..config import settings
from ..db import get_db
from ..models import AudioAsset, AudioChunk, SessionStatus, User, utcnow
from ..schemas import AudioComplete, AudioStart, AudioStatus
from ..security import current_user
from ..storage import get_store
from ..vocab import BROWSER_TYPES, UPLOAD_TYPES

router = APIRouter(prefix="/api/sessions/{session_id}/audio", tags=["audio"])


def _status(a: AudioAsset) -> AudioStatus:
    return AudioStatus(audio_id=a.id, received=[c.index for c in a.chunks], chunk_bytes=settings.chunk_bytes,
                       completed=a.completed_at is not None)


def _base_type(ct: str) -> str:
    return ct.split(";")[0].strip().lower()


@router.post("/start", response_model=AudioStatus)
def start(session_id: str, body: AudioStart, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    if s.status == SessionStatus.consent_declined:
        raise HTTPException(status.HTTP_409_CONFLICT, "Consent was declined: this session cannot hold audio")
    if s.audio is not None:
        if s.audio.completed_at:
            raise HTTPException(status.HTTP_409_CONFLICT, "This session already has its audio")
        return _status(s.audio)  # resume an unfinished capture
    if s.status != SessionStatus.ready_to_record:
        raise HTTPException(status.HTTP_409_CONFLICT, "Every participant must give consent before recording")
    ct = _base_type(body.content_type)
    if body.source == "upload":
        ext = os.path.splitext(body.filename or "")[1].lower()
        if ext not in UPLOAD_TYPES:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only WAV, MP3 or M4A files can be uploaded")
        if ct and ct not in UPLOAD_TYPES[ext] and ct != "application/octet-stream":
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"File type {ct} does not match {ext}")
        if body.total_bytes is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "total_bytes is required for uploads")
    elif ct not in BROWSER_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"Unsupported recording format {ct}")
    if body.total_bytes and body.total_bytes > settings.max_upload_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File is over the {settings.max_upload_bytes // (1024*1024)} MB limit")
    if body.duration_seconds and body.duration_seconds > settings.max_upload_minutes * 60:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Recording is over {settings.max_upload_minutes} minutes")
    a = AudioAsset(session_id=s.id, source=body.source, filename=body.filename, content_type=ct or "application/octet-stream",
                   total_bytes=body.total_bytes, duration_seconds=body.duration_seconds)
    s.audio = a
    s.status = SessionStatus.recording
    db.commit()
    db.refresh(a)
    return _status(a)


@router.get("/status", response_model=AudioStatus)
def audio_status(session_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    if s.audio is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No audio started")
    return _status(s.audio)


@router.put("/chunks/{index}", response_model=AudioStatus)
async def put_chunk(session_id: str, index: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    a = s.audio
    if a is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Start the audio first")
    if a.completed_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Audio is complete")
    if index < 0 or index > 100_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Bad chunk index")
    data = await request.body()
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Empty chunk")
    if len(data) > settings.chunk_bytes * 2:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Chunk too large")
    received = sum(c.size for c in a.chunks if c.index != index) + len(data)
    if received > settings.max_upload_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Audio is over the size limit")
    digest = get_store().put_chunk(a.id, index, data)
    existing = next((c for c in a.chunks if c.index == index), None)
    if existing:  # a retry: replace, so the last delivered copy wins
        existing.size, existing.sha256 = len(data), digest
    else:
        a.chunks.append(AudioChunk(index=index, size=len(data), sha256=digest))
    db.commit()
    db.refresh(a)
    return _status(a)


@router.post("/complete", response_model=AudioStatus)
def complete(session_id: str, body: AudioComplete, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    a = s.audio
    if a is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Start the audio first")
    if a.completed_at:
        return _status(a)
    have = {c.index for c in a.chunks}
    missing = [i for i in range(body.total_chunks) if i not in have]
    if missing or len(have) != body.total_chunks:
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": "Chunks missing", "missing": missing[:50]})
    size = sum(c.size for c in a.chunks)
    if a.source == "upload" and a.total_bytes and size != a.total_bytes:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Received {size} bytes, expected {a.total_bytes}")
    if body.duration_seconds and body.duration_seconds > settings.max_upload_minutes * 60:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Recording is over {settings.max_upload_minutes} minutes")
    a.total_chunks, a.total_bytes, a.completed_at = body.total_chunks, size, utcnow()
    if body.duration_seconds is not None:
        a.duration_seconds = body.duration_seconds
    s.status = SessionStatus.processing
    enqueue(db, s.id)  # the transcription worker picks this up
    audit.record(db, request, user, "create", "audio", a.id, {"session_id": s.id, "source": a.source, "bytes": size})
    db.commit()
    db.refresh(a)
    return _status(a)


@router.get("")
def play(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_session_for(db, user, session_id)
    a = s.audio
    if a is None or a.completed_at is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No finished audio for this session")
    audit.record(db, request, user, "play", "audio", a.id, {"session_id": s.id})
    db.commit()
    store, count = get_store(), a.total_chunks or 0
    return StreamingResponse(store.iter_audio(a.id, count), media_type=a.content_type,
                             headers={"Cache-Control": "no-store", "Content-Length": str(a.total_bytes or 0)})


@router.delete("", response_model=None, status_code=204)
def discard_unfinished(session_id: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Throw away a capture that was started but never completed, so recording can start again."""
    s = get_session_for(db, user, session_id)
    require_clinician_owner_or_member(user)
    a = s.audio
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No audio started")
    if a.completed_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Finished audio is removed only through consent withdrawal")
    get_store().delete(a.id)
    audit.record(db, request, user, "delete", "audio", a.id, {"session_id": s.id, "reason": "unfinished capture discarded"})
    db.delete(a)
    s.status = SessionStatus.ready_to_record
    db.commit()
