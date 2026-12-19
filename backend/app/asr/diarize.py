"""Basic speaker separation (SPK-01, first cut).

Each transcript segment gets a voice fingerprint (MFCC mean and spread), and segments are grouped into as many
speakers as the session has participants. Labels are S1, S2 ... in order of first speech. This never names anyone:
a clinician maps each label to a participant. Accuracy is to be measured on the synthetic pack (PLT-05) and the
method replaced by a trained diarisation model if it falls short.
"""
import numpy as np

SR = 16_000


def _mel_filterbank(n_filters: int = 26, n_fft: int = 512, sr: int = SR) -> np.ndarray:
    def hz_to_mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel_to_hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    mels = np.linspace(hz_to_mel(0), hz_to_mel(sr / 2), n_filters + 2)
    bins = np.floor((n_fft + 1) * mel_to_hz(mels) / sr).astype(int)
    fb = np.zeros((n_filters, n_fft // 2 + 1))
    for i in range(1, n_filters + 1):
        lo, mid, hi = bins[i - 1], bins[i], bins[i + 1]
        if mid > lo:
            fb[i - 1, lo:mid] = (np.arange(lo, mid) - lo) / (mid - lo)
        if hi > mid:
            fb[i - 1, mid:hi] = (hi - np.arange(mid, hi)) / (hi - mid)
    return fb


_FB = _mel_filterbank()
_N_CEPS = 13
_DCT = np.cos(np.pi / _FB.shape[0] * (np.arange(_FB.shape[0]) + 0.5)[None, :] * np.arange(_N_CEPS)[:, None])


def mfcc(signal: np.ndarray) -> np.ndarray:
    frame, hop, n_fft = 400, 160, 512  # 25 ms frames every 10 ms
    if len(signal) < frame:
        signal = np.pad(signal, (0, frame - len(signal)))
    n = 1 + (len(signal) - frame) // hop
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    frames = signal[idx] * np.hamming(frame)
    power = np.abs(np.fft.rfft(frames, n_fft)) ** 2 / n_fft
    energy = power.sum(axis=1)
    keep = energy > max(energy.max() * 1e-3, 1e-10)  # drop near-silent frames
    if keep.sum() >= 3:
        power = power[keep]
    logmel = np.log(power @ _FB.T + 1e-10)
    return logmel @ _DCT.T


def embed(signal: np.ndarray) -> np.ndarray:
    feats = mfcc(signal)[:, 1:]  # c0 is loudness, which says more about the microphone than the voice
    return np.concatenate([feats.mean(axis=0), feats.std(axis=0)])


def _kmeans(x: np.ndarray, k: int, iters: int = 50) -> np.ndarray:
    # Farthest-first start: deterministic, and puts the first centres on clearly different voices.
    centres = [x[0]]
    for _ in range(1, k):
        d = np.min([((x - c) ** 2).sum(axis=1) for c in centres], axis=0)
        centres.append(x[int(np.argmax(d))])
    c = np.array(centres)
    labels = np.zeros(len(x), dtype=int)
    for _ in range(iters):
        new = np.argmin(((x[:, None, :] - c[None, :, :]) ** 2).sum(axis=2), axis=1)
        if np.array_equal(new, labels) and _ > 0:
            break
        labels = new
        for j in range(k):
            if (labels == j).any():
                c[j] = x[labels == j].mean(axis=0)
    return labels


def assign_speakers(audio: np.ndarray, spans: list[tuple[float, float]], n_speakers: int) -> list[str]:
    """Return a label (S1, S2 ...) for each (start, end) span in seconds."""
    if not spans:
        return []
    k = max(1, min(n_speakers, len(spans)))
    if k == 1:
        return ["S1"] * len(spans)
    vecs = []
    for start, end in spans:
        piece = audio[int(start * SR):max(int(end * SR), int(start * SR) + 400)]
        vecs.append(embed(piece if len(piece) else np.zeros(400, dtype=np.float32)))
    x = np.array(vecs)
    x = (x - x.mean(axis=0)) / (x.std(axis=0) + 1e-6)
    raw = _kmeans(x, k)
    order: dict[int, str] = {}
    for r in raw:
        if r not in order:
            order[r] = f"S{len(order) + 1}"
    return [order[r] for r in raw]
