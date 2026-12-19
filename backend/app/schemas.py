from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import ConsentStatus, Role, SessionStatus
from .vocab import CONSENT_METHODS, DEPARTMENTS, INTERACTION_TYPES, PARTICIPANT_ROLES


class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginIn(BaseModel):
    email: str
    password: str


class UserOut(Orm):
    id: str
    email: str
    full_name: str
    role: Role
    is_active: bool


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=200)
    role: Role
    password: str = Field(min_length=10)


class UserUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class ParticipantIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    role: str

    @field_validator("role")
    @classmethod
    def known_role(cls, v: str) -> str:
        if v not in PARTICIPANT_ROLES:
            raise ValueError(f"role must be one of {PARTICIPANT_ROLES}")
        return v


class SessionCreate(BaseModel):
    department: str
    interaction_type: str
    encounter_reference: str = Field(min_length=1, max_length=120)
    participants: list[ParticipantIn] = Field(min_length=2)
    member_emails: list[str] = []
    reviewer_email: str | None = None

    @field_validator("department")
    @classmethod
    def known_department(cls, v: str) -> str:
        if v not in DEPARTMENTS:
            raise ValueError("department must be chosen from the list")
        return v

    @field_validator("interaction_type")
    @classmethod
    def known_type(cls, v: str) -> str:
        if v not in INTERACTION_TYPES:
            raise ValueError("interaction_type must be chosen from the list")
        return v


class ParticipantOut(Orm):
    id: str
    position: int
    display_name: str
    role: str
    consent_status: ConsentStatus
    consent_at: datetime | None
    consent_method: str | None
    consent_captured_by_id: str | None


class AudioOut(Orm):
    source: str
    filename: str | None
    content_type: str
    total_chunks: int | None
    total_bytes: int | None
    duration_seconds: float | None
    completed_at: datetime | None


class SessionOut(Orm):
    id: str
    department: str
    interaction_type: str
    encounter_reference: str
    status: SessionStatus
    created_by_id: str
    reviewer_id: str | None
    created_at: datetime
    updated_at: datetime
    participants: list[ParticipantOut]
    audio: AudioOut | None


class SessionListItem(BaseModel):
    id: str
    created_at: datetime
    department: str
    interaction_type: str
    encounter_reference: str
    status: SessionStatus
    participant_count: int
    consent_summary: str
    has_audio: bool


class ConsentIn(BaseModel):
    status: ConsentStatus
    method: str

    @field_validator("status")
    @classmethod
    def not_pending(cls, v: ConsentStatus) -> ConsentStatus:
        if v not in (ConsentStatus.given, ConsentStatus.declined):
            raise ValueError("status must be given or declined")
        return v

    @field_validator("method")
    @classmethod
    def known_method(cls, v: str) -> str:
        if v not in CONSENT_METHODS:
            raise ValueError(f"method must be one of {CONSENT_METHODS}")
        return v


class AudioStart(BaseModel):
    source: str = Field(pattern="^(browser|upload)$")
    content_type: str
    filename: str | None = None
    total_bytes: int | None = Field(default=None, ge=1)
    duration_seconds: float | None = Field(default=None, ge=0)


class AudioStatus(BaseModel):
    audio_id: str
    received: list[int]
    chunk_bytes: int
    completed: bool


class AudioComplete(BaseModel):
    total_chunks: int = Field(ge=1)
    duration_seconds: float | None = Field(default=None, ge=0)


class AuditOut(Orm):
    id: int
    at: datetime
    user_id: str | None
    user_email: str | None
    role: str | None
    action: str
    object_type: str
    object_id: str | None
    source_ip: str | None
    detail: dict | None
