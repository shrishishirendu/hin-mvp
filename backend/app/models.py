"""Data model: users, recording sessions, participants, consent, audio, transcripts, glossary and audit."""
import enum
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


class Role(str, enum.Enum):
    clinician = "clinician"
    reviewer = "reviewer"
    admin = "admin"


class SessionStatus(str, enum.Enum):
    awaiting_consent = "awaiting_consent"
    consent_declined = "consent_declined"
    ready_to_record = "ready_to_record"
    recording = "recording"
    processing = "processing"
    ready_for_review = "ready_for_review"
    approved = "approved"
    withdrawn = "withdrawn"  # consent withdrawn after recording; audio and everything made from it deleted (REC-05)


class ConsentStatus(str, enum.Enum):
    pending = "pending"
    given = "given"
    declined = "declined"
    withdrawn = "withdrawn"


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(Enum(Role, native_enum=False))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RecordingSession(Base):
    __tablename__ = "recording_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    department: Mapped[str] = mapped_column(String(80))
    interaction_type: Mapped[str] = mapped_column(String(80))
    encounter_reference: Mapped[str] = mapped_column(String(120))
    status: Mapped[SessionStatus] = mapped_column(Enum(SessionStatus, native_enum=False, length=32), default=SessionStatus.awaiting_consent)
    created_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    reviewer_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    patient_id: Mapped[str | None] = mapped_column(ForeignKey("patients.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    patient: Mapped["Patient | None"] = relationship(foreign_keys=[patient_id])
    patient_match: Mapped["PatientMatch | None"] = relationship(cascade="all, delete-orphan", uselist=False)
    participants: Mapped[list["Participant"]] = relationship(back_populates="session", cascade="all, delete-orphan", order_by="Participant.position")
    members: Mapped[list["SessionMember"]] = relationship(cascade="all, delete-orphan")
    audio: Mapped["AudioAsset | None"] = relationship(back_populates="session", cascade="all, delete-orphan", uselist=False)
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])


class SessionMember(Base):
    """A clinician added to a session (besides its creator) who may access it."""
    __tablename__ = "session_members"
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


class Participant(Base):
    """A person in the conversation. Not a user account: patients are participants, never users."""
    __tablename__ = "participants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(60))
    consent_status: Mapped[ConsentStatus] = mapped_column(Enum(ConsentStatus, native_enum=False, length=32), default=ConsentStatus.pending)
    consent_captured_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_method: Mapped[str | None] = mapped_column(String(40), nullable=True)

    session: Mapped[RecordingSession] = relationship(back_populates="participants")


class AudioAsset(Base):
    __tablename__ = "audio_assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), unique=True)
    source: Mapped[str] = mapped_column(String(20))  # "browser" or "upload"
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_type: Mapped[str] = mapped_column(String(80))
    total_chunks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[RecordingSession] = relationship(back_populates="audio")
    chunks: Mapped[list["AudioChunk"]] = relationship(cascade="all, delete-orphan", order_by="AudioChunk.index")


class AudioChunk(Base):
    __tablename__ = "audio_chunks"
    __table_args__ = (UniqueConstraint("audio_id", "index"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    audio_id: Mapped[str] = mapped_column(ForeignKey("audio_assets.id", ondelete="CASCADE"), index=True)
    index: Mapped[int] = mapped_column(Integer)
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))


class AuditEvent(Base):
    """Append-only. UPDATE and DELETE are rejected by database triggers (see audit.py)."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    user_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    action: Mapped[str] = mapped_column(String(40), index=True)
    object_type: Mapped[str] = mapped_column(String(40))
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


class TranscriptionJob(Base):
    """One run of speech to text over a session's audio. The worker claims queued jobs."""
    __tablename__ = "transcription_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), index=True)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus, native_enum=False, length=32), default=JobStatus.queued, index=True)
    engine: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Transcript(Base):
    """A version of a session's transcript (TRN-04). Version 1 is the engine's output and is never changed;
    each correction adds a new version. segments is a list of
    {id, start, end, speaker, text, unclear, edited, words: [{text, start, end, p}]}."""
    __tablename__ = "transcripts"
    __table_args__ = (UniqueConstraint("session_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20))  # "asr" or "edit"
    engine: Mapped[str | None] = mapped_column(String(80), nullable=True)
    glossary_version: Mapped[str] = mapped_column(String(40))
    segments: Mapped[list] = mapped_column(JSON)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class SpeakerAssignment(Base):
    """Which session participant a diarised speaker label is (SPK-01). Set by a clinician, never inferred from voice."""
    __tablename__ = "speaker_assignments"
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), primary_key=True)
    speaker: Mapped[str] = mapped_column(String(10), primary_key=True)
    participant_id: Mapped[str] = mapped_column(ForeignKey("participants.id", ondelete="CASCADE"))


class GlossaryEntry(Base):
    """Entries an admin adds on top of the versioned glossary file (KNW-01)."""
    __tablename__ = "glossary_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    term: Mapped[str] = mapped_column(String(200), unique=True)
    type: Mapped[str] = mapped_column(String(30))
    abbreviations: Mapped[list] = mapped_column(JSON, default=list)
    synonyms: Mapped[list] = mapped_column(JSON, default=list)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Extraction(Base):
    """One run of clinical context extraction over one transcript version (CTX-01..05). It is also the job the worker claims.
    When a newer transcript version exists, the extraction is stale and can be run again (TRN-04)."""
    __tablename__ = "extractions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), index=True)
    transcript_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus, native_enum=False, length=32), default=JobStatus.queued, index=True)
    engine: Mapped[str | None] = mapped_column(String(80), nullable=True)
    glossary_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # {department, interaction_type, confidence, reason, decided: None|"accepted"|"kept"} (CTX-04)
    suggestion: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    dropped: Mapped[int] = mapped_column(Integer, default=0)  # items the engine gave that did not match their source line
    requested_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    items: Mapped[list["ClinicalItem"]] = relationship(cascade="all, delete-orphan", order_by="ClinicalItem.position")


class ClinicalItem(Base):
    """A finding (symptom, condition, medicine, allergy, investigation, procedure, vital, finding) or an action,
    always tied to the transcript line it came from, with the exact words as said."""
    __tablename__ = "clinical_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    extraction_id: Mapped[str] = mapped_column(ForeignKey("extractions.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))  # "finding" or "action"
    type: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(String(300))
    source_text: Mapped[str] = mapped_column(String(1000))
    segment_id: Mapped[str] = mapped_column(String(20))
    value: Mapped[str | None] = mapped_column(String(60), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    unit_missing: Mapped[bool] = mapped_column(default=False)
    dose: Mapped[str | None] = mapped_column(String(80), nullable=True)
    frequency: Mapped[str | None] = mapped_column(String(80), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(200), nullable=True)
    negated: Mapped[bool] = mapped_column(default=False)
    uncertain: Mapped[bool] = mapped_column(default=False)
    historical: Mapped[bool] = mapped_column(default=False)
    confidence: Mapped[float] = mapped_column(Float)
    in_glossary: Mapped[bool | None] = mapped_column(nullable=True)
    # CTX-05: "none" (no review needed), "open", "confirmed", "corrected", "rejected"
    review_status: Mapped[str] = mapped_column(String(12), default="none")
    review_reasons: Mapped[list] = mapped_column(JSON, default=list)
    corrected_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    reviewed_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Actions (CTX-03): owner and due only when stated, otherwise "not stated".
    owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    due: Mapped[str | None] = mapped_column(String(80), nullable=True)
    edited: Mapped[bool] = mapped_column(default=False)
    confirmed: Mapped[bool] = mapped_column(default=False)
    confirmed_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReportStatus(str, enum.Enum):
    draft = "draft"
    in_review = "in_review"
    approved = "approved"
    superseded = "superseded"  # an approved report replaced by an approved amendment


class Report(Base):
    """A date-wise interaction report (RPT-01..03). Revision 1 is the first draft; an amendment to an approved report
    is a new revision with a reason. sections is a list of {key, title, bullets: [{id, text, sources: [{segment_id, start}],
    edited}]}; every bullet has at least one source line (RPT-02)."""
    __tablename__ = "reports"
    __table_args__ = (UniqueConstraint("session_id", "revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[ReportStatus] = mapped_column(Enum(ReportStatus, native_enum=False, length=32), default=ReportStatus.draft)
    extraction_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    transcript_version: Mapped[int] = mapped_column(Integer)
    engine: Mapped[str] = mapped_column(String(80))
    sections: Mapped[list] = mapped_column(JSON)
    dropped: Mapped[int] = mapped_column(Integer, default=0)  # generated sentences with no source, left out
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    amendment_of_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    amendment_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    submitted_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Patient(Base):
    """A patient's health profile (PRF-01..04). Synthetic only in this MVP. Patients are never user accounts."""
    __tablename__ = "patients"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mrn: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    given_name: Mapped[str] = mapped_column(String(100))
    family_name: Mapped[str] = mapped_column(String(100))
    date_of_birth: Mapped[date] = mapped_column(Date)
    sex: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PatientMatch(Base):
    """How a session was linked to a patient (PRF-02). Uncertain matches wait for a person; they are never guessed.
    status: "linked" (certain match), "created" (new patient), "selected" (picked from the list), "needs_review", "resolved"."""
    __tablename__ = "patient_matches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("recording_sessions.id", ondelete="CASCADE"), unique=True)
    entered: Mapped[dict] = mapped_column(JSON)  # what the clinician typed: mrn, given_name, family_name, date_of_birth, sex
    status: Mapped[str] = mapped_column(String(20))
    method: Mapped[str] = mapped_column(String(200))  # why: "MRN, name and date of birth agree", ...
    candidate_ids: Mapped[list] = mapped_column(JSON, default=list)
    decision: Mapped[str | None] = mapped_column(String(20), nullable=True)  # "link" or "new" when a person resolved it
    decided_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PatientFact(Base):
    """A medicine or allergy on the patient's list (PRF-03). Its state is the after-state of its latest event."""
    __tablename__ = "patient_facts"
    __table_args__ = (UniqueConstraint("patient_id", "kind", "key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12))  # "medicine" or "allergy"
    key: Mapped[str] = mapped_column(String(120))  # normalised name
    name: Mapped[str] = mapped_column(String(200))
    dose: Mapped[str | None] = mapped_column(String(80), nullable=True)
    frequency: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reaction: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # "active" or "stopped"
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    events: Mapped[list["PatientFactEvent"]] = relationship(cascade="all, delete-orphan", order_by="PatientFactEvent.at")


class PatientFactEvent(Base):
    """One change to a medicine or allergy, with where it came from: an approved report line or a clinician's entry."""
    __tablename__ = "patient_fact_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    fact_id: Mapped[str] = mapped_column(ForeignKey("patient_facts.id", ondelete="CASCADE"), index=True)
    change: Mapped[str] = mapped_column(String(12))  # added, updated, confirmed, stopped, restarted
    state: Mapped[dict] = mapped_column(JSON)  # after-state: name, dose, frequency, reaction, status
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    provenance: Mapped[str] = mapped_column(String(20))  # "encounter" or "clinician_entered"
    session_id: Mapped[str | None] = mapped_column(ForeignKey("recording_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    report_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    segment_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source_text: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)  # when it happened (encounter time)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Observation(Base):
    """A reading (PRF-04), labelled by where it came from: patient_reported, device, imported or clinician_verified.
    A clinician can verify a reading later; its original source stays."""
    __tablename__ = "observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(20))  # bp, temp, hr, spo2, rr, weight, glucose
    value: Mapped[float] = mapped_column(Float)
    value2: Mapped[float | None] = mapped_column(Float, nullable=True)  # diastolic for bp
    unit: Mapped[str] = mapped_column(String(20))
    unit_assumed: Mapped[bool] = mapped_column(default=False)  # unit not said aloud; the standard unit is shown
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(20))
    device: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    session_id: Mapped[str | None] = mapped_column(ForeignKey("recording_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    report_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    segment_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source_text: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    entered_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    verified_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MonitorRule(Base):
    """A deviation rule (MON-03). A clinician writes it with a rationale; it flags nothing until a reviewer approves it.
    Approved rules are never edited: they are retired and replaced, so every flag names the exact rule that raised it.
    kind: "above" / "below" (a fixed value) or "rise" / "fall" (change from the patient's own baseline, absolute or %).
    part: for blood pressure, "systolic" or "diastolic". A rule fires when the last `consecutive` clean readings all meet
    it within `within_days`."""
    __tablename__ = "monitor_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(20))
    part: Mapped[str | None] = mapped_column(String(12), nullable=True)
    kind: Mapped[str] = mapped_column(String(10))
    amount: Mapped[float] = mapped_column(Float)
    amount_unit: Mapped[str] = mapped_column(String(10))  # "value" (the measure's unit) or "percent"
    consecutive: Mapped[int] = mapped_column(Integer, default=1)
    within_days: Mapped[int] = mapped_column(Integer, default=14)
    patient_id: Mapped[str | None] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=True, index=True)
    rationale: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft, approved, rejected, retired
    created_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    retired_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    urgency: Mapped[str | None] = mapped_column(String(10), nullable=True, default="routine")  # routine, urgent (ESC-02)


class Deviation(Base):
    """A possible deviation raised by an approved rule (MON-03), with the readings that met it and the baseline then.
    It clears by itself when newer readings no longer meet the rule; the record stays."""
    __tablename__ = "deviations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("monitor_rules.id"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default="open")  # open, cleared
    summary: Mapped[str] = mapped_column(String(400))
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list)
    baseline: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    limits: Mapped[list] = mapped_column(JSON, default=list)  # what the flag cannot tell you (MON-04 exclusions, sources)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AlertPathway(Base):
    """Who receives alerts of one urgency, and who gets them if nobody acknowledges in time (ESC-02).
    An admin or privacy officer writes it; it routes nothing until a clinical reviewer approves it. Approved pathways are
    never edited, only retired, so every alert names the exact pathway that routed it."""
    __tablename__ = "alert_pathways"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    urgency: Mapped[str] = mapped_column(String(10))  # routine, urgent
    first: Mapped[str] = mapped_column(String(20))  # "treating_clinician" or "user"
    first_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    ack_minutes: Mapped[int] = mapped_column(Integer)
    escalate_to_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    rationale: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft, approved, rejected, retired
    created_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Alert(Base):
    """An alert sent to a person (ESC-01..03). It copies what changed, when, the evidence and its limits at the moment
    it was raised, so what the recipient saw can be audited later even if readings change. It closes only when a person
    records an outcome; a flag clearing by itself is noted but does not close it."""
    __tablename__ = "alerts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    deviation_id: Mapped[str | None] = mapped_column(ForeignKey("deviations.id"), nullable=True, unique=True)
    observation_id: Mapped[str | None] = mapped_column(ForeignKey("observations.id"), nullable=True, unique=True)
    rule_id: Mapped[str | None] = mapped_column(ForeignKey("monitor_rules.id"), nullable=True, index=True)
    pathway_id: Mapped[str | None] = mapped_column(ForeignKey("alert_pathways.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(12))  # "deviation" or "red_flag"
    urgency: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(200))
    what_changed: Mapped[str] = mapped_column(String(400))
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    baseline: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    limits: Mapped[list] = mapped_column(JSON, default=list)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    emergency_guidance: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(14), default="open")  # open, acknowledged, closed
    level: Mapped[int] = mapped_column(Integer, default=1)  # 1 first recipient, 2 escalated
    assigned_to_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    routing_note: Mapped[str] = mapped_column(String(300))
    ack_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(30), nullable=True)
    outcome_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    closed_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    flag_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlertEvent(Base):
    """Everything that happened to an alert, in order (ESC-03): raised, routed, escalated, acknowledged, closed."""
    __tablename__ = "alert_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    alert_id: Mapped[str] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    to_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
