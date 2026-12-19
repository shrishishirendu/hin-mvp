"""Runtime settings, read from environment variables."""
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.getenv("HIN_DATABASE_URL", "sqlite:///./hin.db"))
    jwt_secret: str = field(default_factory=lambda: os.getenv("HIN_JWT_SECRET", "dev-only-change-me-this-is-not-a-secret-key"))
    jwt_ttl_minutes: int = field(default_factory=lambda: int(os.getenv("HIN_JWT_TTL_MINUTES", "480")))
    # Fernet key (urlsafe base64, 32 bytes). Generated for dev if missing; set it in any shared environment.
    audio_key: str | None = field(default_factory=lambda: os.getenv("HIN_AUDIO_KEY"))
    audio_dir: str = field(default_factory=lambda: os.getenv("HIN_AUDIO_DIR", "./data/audio"))
    max_upload_minutes: int = 60
    max_upload_bytes: int = field(default_factory=lambda: int(os.getenv("HIN_MAX_UPLOAD_BYTES", str(500 * 1024 * 1024))))
    chunk_bytes: int = 1024 * 1024
    seed_demo_users: bool = field(default_factory=lambda: os.getenv("HIN_SEED_DEMO_USERS", "1") == "1")


settings = Settings()
