"""Render a synthetic scenario to speech with eSpeak NG (offline, robotic but clear) as an M4A file.

The app offers the result as a one-click sample consult, so transcription can be tried without a microphone.
Usage: python synthetic/make_spoken_sample.py scenarios/01-gp-visit.json out.m4a
Needs espeak-ng on PATH and the PyAV package. Two voices that sound clearly different stand in for the two people.
"""
import io
import json
import subprocess
import sys
import wave

import av
import numpy as np

VOICES = ["en-gb-x-rp+m3", "en-us+f4", "en+m5", "en-us+f2"]


def render(scenario: dict) -> tuple[np.ndarray, int]:
    pcm, rate = [], 22050
    for turn in scenario["turns"]:
        out = subprocess.run(["espeak-ng", "-v", VOICES[turn["speaker"] % len(VOICES)], "-s", "155", "-a", "120", "--stdout", turn["text"]],
                             capture_output=True, check=True).stdout
        w = wave.open(io.BytesIO(out))
        rate = w.getframerate()
        pcm.append(np.frombuffer(w.readframes(10 ** 9), dtype="<i2"))  # espeak's streamed header has no real length
        pcm.append(np.zeros(int(rate * 0.5), dtype="<i2"))
    return np.concatenate(pcm), rate


def write_m4a(samples: np.ndarray, rate: int, path: str) -> None:
    with av.open(path, "w", format="ipod") as c:
        stream = c.add_stream("aac", rate=44100)
        stream.cctx.bit_rate, stream.cctx.layout = 48000, "mono"
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = rate
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=44100, frame_size=1024)
        for f in resampler.resample(frame) + resampler.resample(None):
            for p in stream.encode(f):
                c.mux(p)
        for p in stream.encode(None):
            c.mux(p)


if __name__ == "__main__":
    scenario = json.load(open(sys.argv[1]))
    samples, rate = render(scenario)
    write_m4a(samples, rate, sys.argv[2])
    print(f"{sys.argv[2]}: {len(samples) / rate:.0f} s, {len(scenario['turns'])} turns")
