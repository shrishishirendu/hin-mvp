"""Runtime settings, read from environment variables."""
import os
from dataclasses import dataclass, field


def _database_url() -> str:
    """HIN_DATABASE_URL wins; otherwise a platform-provided DATABASE_URL (Railway, Heroku style) is used with the psycopg driver."""
    url = os.getenv("HIN_DATABASE_URL") or os.getenv("DATABASE_URL") or "sqlite:///./hin.db"
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=_database_url)
    jwt_secret: str = field(default_factory=lambda: os.getenv("HIN_JWT_SECRET", "dev-only-change-me-this-is-not-a-secret-key"))
    jwt_ttl_minutes: int = field(default_factory=lambda: int(os.getenv("HIN_JWT_TTL_MINUTES", "480")))
    # Fernet key (urlsafe base64, 32 bytes). Generated for dev if missing; set it in any shared environment.
    audio_key: str | None = field(default_factory=lambda: os.getenv("HIN_AUDIO_KEY"))
    audio_dir: str = field(default_factory=lambda: os.getenv("HIN_AUDIO_DIR", "./data/audio"))
    max_upload_minutes: int = 60
    max_upload_bytes: int = field(default_factory=lambda: int(os.getenv("HIN_MAX_UPLOAD_BYTES", str(500 * 1024 * 1024))))
    chunk_bytes: int = 1024 * 1024
    # Creates (or re-activates) one admin on startup when both are set. Use instead of demo users outside staging.
    bootstrap_admin_email: str | None = field(default_factory=lambda: os.getenv("HIN_BOOTSTRAP_ADMIN_EMAIL"))
    bootstrap_admin_password: str | None = field(default_factory=lambda: os.getenv("HIN_BOOTSTRAP_ADMIN_PASSWORD"))
    environment: str = field(default_factory=lambda: os.getenv("HIN_ENVIRONMENT", "local"))
    seed_demo_users: bool = field(default_factory=lambda: os.getenv("HIN_SEED_DEMO_USERS", "1") == "1")
    # Speech to text (TRN-01..03). "whisper" runs faster-whisper locally on CPU; "fake" is for tests only.
    asr_engine: str = field(default_factory=lambda: os.getenv("HIN_ASR_ENGINE", "whisper"))
    whisper_model: str = field(default_factory=lambda: os.getenv("HIN_WHISPER_MODEL", "base.en"))
    whisper_model_dir: str | None = field(default_factory=lambda: os.getenv("HIN_WHISPER_MODEL_DIR"))
    # Pretrained speaker-embedding model (ONNX, sherpa-onnx). Without it, a basic voice fingerprint is used (SPK-01).
    speaker_model: str | None = field(default_factory=lambda: os.getenv("HIN_SPEAKER_MODEL"))
    # Words the engine is less sure of than this are highlighted for review (TRN-02).
    low_confidence: float = field(default_factory=lambda: float(os.getenv("HIN_LOW_CONFIDENCE", "0.6")))
    # Clinical context extraction (CTX-01..05). "auto" uses Claude when ANTHROPIC_API_KEY is set, else the rule-based extractor.
    extract_engine: str = field(default_factory=lambda: os.getenv("HIN_EXTRACT_ENGINE", "auto"))
    claude_model: str = field(default_factory=lambda: os.getenv("HIN_CLAUDE_MODEL", "claude-opus-5-5"))
    claude_effort: str = field(default_factory=lambda: os.getenv("HIN_CLAUDE_EFFORT", "medium"))
    # Extracted items less certain than this go on the review list (CTX-05).
    review_confidence: float = field(default_factory=lambda: float(os.getenv("HIN_REVIEW_CONFIDENCE", "0.7")))
    # Background transcription worker; tests run jobs directly instead.
    run_worker: bool = field(default_factory=lambda: os.getenv("HIN_RUN_WORKER", "1") == "1")


settings = Settings()
