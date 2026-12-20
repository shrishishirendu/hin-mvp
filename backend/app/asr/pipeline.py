"""Transcription jobs: claim, decode, transcribe, separate speakers, save version 1 (TRN-01..03, SPK-01)."""
import logging
import threading
import time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import audit
from ..extract import pipeline as extraction
from ..knowledge import all_entries, build_prompt, current_version
from ..models import (JobStatus, RecordingSession, SessionStatus, Transcript, TranscriptionJob, utcnow)
from ..storage import get_store
from .diarize import assign_speakers, get_embedder
from .engines import SAMPLE_RATE, RawSegment, decode_audio, get_engine

log = logging.getLogger(__name__)

# Whisper's usual signs that a stretch is not clear speech. Such text is a guess, so it is shown as [unclear], never as words.
NO_SPEECH_PROB, LOW_LOGPROB, HIGH_COMPRESSION = 0.6, -1.0, 2.4


def is_unclear(s: RawSegment) -> bool:
    return (s.no_speech_prob > NO_SPEECH_PROB and s.avg_logprob < LOW_LOGPROB) or s.compression_ratio > HIGH_COMPRESSION


def enqueue(db: Session, session_id: str) -> TranscriptionJob:
    job = TranscriptionJob(session_id=session_id)
    db.add(job)
    return job


def claim_next(db: Session) -> str | None:
    job_id = db.scalar(select(TranscriptionJob.id).where(TranscriptionJob.status == JobStatus.queued)
                       .order_by(TranscriptionJob.created_at).limit(1))
    if job_id is None:
        return None
    res = db.execute(update(TranscriptionJob).where(TranscriptionJob.id == job_id, TranscriptionJob.status == JobStatus.queued)
                     .values(status=JobStatus.running, started_at=utcnow()))
    db.commit()
    return job_id if res.rowcount == 1 else None


def _fail(db: Session, job: TranscriptionJob, message: str) -> None:
    job.status, job.error, job.finished_at = JobStatus.failed, message[:1000], utcnow()
    db.commit()


def run_job(db: Session, job_id: str) -> None:
    job = db.get(TranscriptionJob, job_id)
    s = db.get(RecordingSession, job.session_id)
    a = s.audio if s else None
    if s is None or a is None or a.completed_at is None or s.status != SessionStatus.processing:
        return _fail(db, job, "The session has no finished audio waiting for transcription")
    try:
        data = b"".join(get_store().iter_audio(a.id, a.total_chunks or 0))
        audio = decode_audio(data)
        seconds = len(audio) / SAMPLE_RATE
        entries = all_entries(db)
        glossary_version = current_version(db)
        engine = get_engine()
        engine_name = f"{engine.name} + {get_embedder().name}"
        job.engine, job.audio_seconds = engine_name, seconds
        db.commit()
        raw = engine.transcribe(audio, build_prompt(entries))
        labels = assign_speakers(audio, [(r.start, r.end) for r in raw], len(s.participants))
    except Exception as e:  # noqa: BLE001 - any failure is shown to the clinician with a retry
        log.exception("Transcription failed for job %s", job_id)
        db.rollback()
        return _fail(db, db.get(TranscriptionJob, job_id), f"{type(e).__name__}: {e}")

    segments = []
    for i, (r, label) in enumerate(zip(raw, labels)):
        unclear = is_unclear(r)
        segments.append({
            "id": f"s{i}", "start": round(r.start, 2), "end": round(r.end, 2), "speaker": label,
            "text": "[unclear]" if unclear else r.text, "unclear": unclear, "edited": False,
            "words": [] if unclear else [{"text": w.text, "start": round(w.start, 2), "end": round(w.end, 2), "p": round(w.p, 3)} for w in r.words],
        })

    db.refresh(s)
    if s.status != SessionStatus.processing or s.audio is None:  # consent withdrawn while we worked: keep nothing
        return _fail(db, job, "Consent was withdrawn during transcription; nothing was kept")
    if a.duration_seconds is None:
        a.duration_seconds = seconds
    t = Transcript(session_id=s.id, version=1, source="asr", engine=engine_name, glossary_version=glossary_version, segments=segments)
    db.add(t)
    extraction.enqueue(db, s.id, 1)  # clinical context is drafted straight after the transcript (CTX-01)
    s.status = SessionStatus.ready_for_review
    job.status, job.finished_at = JobStatus.done, utcnow()
    db.flush()
    audit.record(db, None, None, "create", "transcript", t.id,
                 {"session_id": s.id, "version": 1, "engine": engine_name, "glossary_version": glossary_version,
                  "segments": len(segments), "audio_seconds": round(seconds, 1)})
    db.commit()


def process_pending(db_factory, limit: int | None = None) -> int:
    done = 0
    while limit is None or done < limit:
        with db_factory() as db:
            job_id = claim_next(db)
            if job_id is None:
                return done
            run_job(db, job_id)
        done += 1
    return done


def recover(db_factory) -> None:
    """On start: jobs cut off by a restart run again, and finished audio with no job gets one."""
    with db_factory() as db:
        db.execute(update(TranscriptionJob).where(TranscriptionJob.status == JobStatus.running)
                   .values(status=JobStatus.queued, started_at=None))
        waiting = db.scalars(select(RecordingSession).where(RecordingSession.status == SessionStatus.processing)).all()
        for s in waiting:
            has_job = db.scalar(select(TranscriptionJob.id).where(
                TranscriptionJob.session_id == s.id, TranscriptionJob.status.in_([JobStatus.queued, JobStatus.running])))
            if not has_job and s.audio and s.audio.completed_at:
                enqueue(db, s.id)
        extraction.recover(db)
        db.commit()


class Worker:
    def __init__(self, db_factory, interval: float = 2.0):
        self.db_factory, self.interval = db_factory, interval
        self._stop = threading.Event()
        self._swept = 0.0
        self._thread = threading.Thread(target=self._loop, name="transcription-worker", daemon=True)

    def start(self):
        recover(self.db_factory)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)

    def _loop(self):
        while not self._stop.is_set():
            try:
                ran = process_pending(self.db_factory, limit=1) + extraction.process_pending(self.db_factory, limit=1)
                if time.monotonic() - self._swept > 30:  # escalate unacknowledged alerts (ESC-02)
                    self._swept = time.monotonic()
                    from ..escalation.service import sweep
                    with self.db_factory() as db:
                        if sweep(db):
                            db.commit()
                if ran == 0:
                    self._stop.wait(self.interval)
            except Exception:  # noqa: BLE001 - keep the worker alive
                log.exception("Transcription worker error")
                time.sleep(self.interval)
