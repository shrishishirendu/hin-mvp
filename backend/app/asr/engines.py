"""Speech engines behind one interface (TRN-03), so Whisper can be swapped for another engine later."""
import io
import logging
import threading
from dataclasses import dataclass, field

import numpy as np

from ..config import settings

log = logging.getLogger(__name__)
SAMPLE_RATE = 16_000


@dataclass
class Word:
    text: str
    start: float
    end: float
    p: float


@dataclass
class RawSegment:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)
    no_speech_prob: float = 0.0
    avg_logprob: float = 0.0
    compression_ratio: float = 1.0


def decode_audio(data: bytes) -> np.ndarray:
    """Any container the browser or an upload gives us (WebM/Opus, Ogg, MP4, WAV, MP3) to 16 kHz mono float32."""
    import av
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    parts = []
    with av.open(io.BytesIO(data), mode="r") as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("No audio stream in the recording")
        for frame in container.decode(stream):
            frame.pts = None
            for out in resampler.resample(frame):
                parts.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            parts.append(out.to_ndarray().reshape(-1))
    if not parts:
        raise ValueError("The recording has no audio samples")
    return np.concatenate(parts).astype(np.float32) / 32768.0


class SpeechEngine:
    name = "base"

    def transcribe(self, audio: np.ndarray, prompt: str | None) -> list[RawSegment]:
        raise NotImplementedError


class WhisperEngine(SpeechEngine):
    """faster-whisper on CPU with int8 weights. The model loads once and is reused."""

    def __init__(self, model: str, model_dir: str | None = None):
        self.model_name, self.model_dir = model, model_dir
        self.name = f"faster-whisper/{model}"
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel
                log.info("Loading Whisper model %s", self.model_name)
                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8", download_root=self.model_dir)
        return self._model

    def transcribe(self, audio: np.ndarray, prompt: str | None) -> list[RawSegment]:
        model = self._load()
        segments, _info = model.transcribe(
            audio, language="en", initial_prompt=prompt, word_timestamps=True, vad_filter=True,
            beam_size=5, condition_on_previous_text=False,
        )
        out = []
        for s in segments:
            words = [Word(text=w.word.strip(), start=float(w.start), end=float(w.end), p=float(w.probability)) for w in (s.words or [])]
            out.append(RawSegment(start=float(s.start), end=float(s.end), text=s.text.strip(), words=words,
                                  no_speech_prob=float(s.no_speech_prob), avg_logprob=float(s.avg_logprob),
                                  compression_ratio=float(s.compression_ratio)))
        return out


class FakeEngine(SpeechEngine):
    """Deterministic stand-in for tests: one segment per 3 seconds of audio, with one uncertain word and one unclear span."""
    name = "fake"
    LINES = ["Good morning, what brings you in today", "I have had chest pain for two days",
             "Any shortness of breath with it", "A little when I walk up the stairs"]

    def transcribe(self, audio: np.ndarray, prompt: str | None) -> list[RawSegment]:
        dur = len(audio) / SAMPLE_RATE
        out, t, i = [], 0.0, 0
        while t + 0.5 < dur:
            end = min(t + 3.0, dur)
            text = self.LINES[i % len(self.LINES)]
            toks = text.split()
            step = (end - t) / len(toks)
            words = [Word(text=w, start=t + k * step, end=t + (k + 1) * step, p=0.3 if (i == 1 and k == 3) else 0.95)
                     for k, w in enumerate(toks)]
            seg = RawSegment(start=t, end=end, text=text, words=words)
            if i == 3:  # an inaudible stretch: the engine guessed, so the pipeline must mark it unclear
                seg.no_speech_prob, seg.avg_logprob = 0.9, -1.5
            out.append(seg)
            t, i = end, i + 1
        return out


_engine: SpeechEngine | None = None


def get_engine() -> SpeechEngine:
    global _engine
    if _engine is None:
        if settings.asr_engine == "fake":
            _engine = FakeEngine()
        elif settings.asr_engine == "whisper":
            _engine = WhisperEngine(settings.whisper_model, settings.whisper_model_dir)
        else:
            raise RuntimeError(f"Unknown HIN_ASR_ENGINE {settings.asr_engine!r}")
    return _engine


def set_engine(engine: SpeechEngine | None) -> None:
    global _engine
    _engine = engine
