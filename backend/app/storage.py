"""Encrypted audio storage (REC-03). Each uploaded chunk is encrypted with Fernet (AES-128-CBC + HMAC) before it touches disk."""
import hashlib
import logging
import os
from pathlib import Path
from typing import Iterator

from cryptography.fernet import Fernet

from .config import settings

log = logging.getLogger(__name__)


class AudioStore:
    def __init__(self, root: str, key: str | None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        if key is None:
            key_file = self.root / ".dev_key"
            if not key_file.exists():
                key_file.write_bytes(Fernet.generate_key())
                os.chmod(key_file, 0o600)
                log.warning("HIN_AUDIO_KEY not set: generated a development key at %s", key_file)
            key = key_file.read_text().strip()
        self.fernet = Fernet(key.encode() if isinstance(key, str) else key)

    def _path(self, audio_id: str, index: int) -> Path:
        return self.root / audio_id / f"{index:06d}.bin"

    def put_chunk(self, audio_id: str, index: int, data: bytes) -> str:
        path = self._path(audio_id, index)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(self.fernet.encrypt(data))
        tmp.replace(path)
        return hashlib.sha256(data).hexdigest()

    def raw_chunk_on_disk(self, audio_id: str, index: int) -> bytes:
        return self._path(audio_id, index).read_bytes()

    def iter_audio(self, audio_id: str, count: int) -> Iterator[bytes]:
        for i in range(count):
            yield self.fernet.decrypt(self._path(audio_id, i).read_bytes())

    def delete(self, audio_id: str) -> None:
        folder = self.root / audio_id
        if folder.exists():
            for f in folder.iterdir():
                f.unlink()
            folder.rmdir()


_store: AudioStore | None = None


def get_store() -> AudioStore:
    global _store
    if _store is None:
        _store = AudioStore(settings.audio_dir, settings.audio_key)
    return _store


def set_store(store: AudioStore) -> None:
    global _store
    _store = store
