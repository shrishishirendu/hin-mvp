"""Turn each scenario script into a WAV file plus a ground-truth transcript (PLT-03).

Uses Piper (https://github.com/rhasspy/piper), an offline text-to-speech engine, so no script text leaves the machine.

    pip install piper-tts
    # download voices into ./voices (see README for the four voice files)
    python generate_audio.py            # writes audio/<id>.wav and audio/<id>.transcript.json

Each turn is synthesised with the voice its speaker is mapped to, separated by 0.6 s of silence, and the
transcript records the exact start and end time of every turn, so transcription and diarisation can be scored.
"""
import argparse
import io
import json
import shutil
import subprocess
import wave
from pathlib import Path

HERE = Path(__file__).parent
VOICES = {  # voice slot -> Piper model file in ./voices
    "female_1": "en_GB-alba-medium.onnx",
    "female_2": "en_US-amy-medium.onnx",
    "male_1": "en_GB-alan-medium.onnx",
    "male_2": "en_US-ryan-medium.onnx",
}
GAP_SECONDS = 0.6


def synthesise(text: str, model: Path) -> tuple[bytes, int]:
    """Return raw 16-bit mono PCM and its sample rate."""
    piper = shutil.which("piper")
    if not piper:
        raise SystemExit("piper not found: pip install piper-tts")
    out = subprocess.run([piper, "--model", str(model), "--output_file", "-"], input=text.encode(),
                         capture_output=True, check=True).stdout
    with wave.open(io.BytesIO(out)) as w:
        return w.readframes(w.getnframes()), w.getframerate()


def build(scenario_path: Path, voices_dir: Path, out_dir: Path) -> None:
    sc = json.loads(scenario_path.read_text())
    pcm, rate, t, segments = bytearray(), None, 0.0, []
    for i, turn in enumerate(sc["turns"]):
        p = sc["participants"][turn["speaker"]]
        audio, r = synthesise(turn["text"], voices_dir / VOICES[p["voice"]])
        if rate is None:
            rate = r
        elif r != rate:
            raise SystemExit(f"All voices must share one sample rate ({rate} vs {r})")
        dur = len(audio) / 2 / rate
        segments.append({"index": i, "speaker": p["name"], "role": p["role"], "start": round(t, 2), "end": round(t + dur, 2), "text": turn["text"]})
        pcm += audio
        silence = int(GAP_SECONDS * rate) * 2
        pcm += b"\0" * silence
        t += dur + GAP_SECONDS
    out_dir.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_dir / f"{sc['id']}.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(bytes(pcm))
    (out_dir / f"{sc['id']}.transcript.json").write_text(json.dumps(
        {"id": sc["id"], "duration_seconds": round(t, 2), "synthetic": True, "segments": segments}, indent=2))
    print(f"{sc['id']}: {t/60:.1f} min, {len(segments)} turns")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default=str(HERE / "voices"))
    ap.add_argument("--out", default=str(HERE / "audio"))
    args = ap.parse_args()
    for path in sorted((HERE / "scenarios").glob("*.json")):
        build(path, Path(args.voices), Path(args.out))
