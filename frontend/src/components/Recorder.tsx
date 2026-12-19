import { useEffect, useRef, useState } from "react";
import { api, putChunk, type AudioStatus } from "../api";

const SLICE_MS = 2000;
const PREFERRED = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];

function fmt(sec: number) {
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

type State = "idle" | "recording" | "paused" | "finishing" | "done" | "error";

/** REC-03: record in the browser. Audio goes up in 2-second chunks; each chunk retries until it lands. */
export default function Recorder({ sessionId, onDone, onStarted }: { sessionId: string; onDone: () => void; onStarted?: () => void }) {
  const [state, setState] = useState<State>("idle");
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [pending, setPending] = useState(0);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);

  const rec = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const ctx = useRef<AudioContext | null>(null);
  const nextIndex = useRef(0);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const inflight = useRef(0);
  const startedAt = useRef(0);
  const accumulated = useRef(0);
  const raf = useRef(0);
  const timer = useRef(0);

  const cleanup = () => {
    cancelAnimationFrame(raf.current);
    clearInterval(timer.current);
    stream.current?.getTracks().forEach((t) => t.stop());
    ctx.current?.close().catch(() => {});
  };
  useEffect(() => cleanup, []);

  const runningSeconds = () => accumulated.current + (startedAt.current ? (performance.now() - startedAt.current) / 1000 : 0);

  const send = (blob: Blob) => {
    if (!blob.size) return;
    const index = nextIndex.current++;
    inflight.current++; setPending(inflight.current);
    // Chunks go up one after another so the server always sees them in order.
    queue.current = queue.current.then(() => putChunk(sessionId, index, blob))
      .catch((e) => { setError(`Upload failed: ${(e as Error).message}`); setState("error"); })
      .finally(() => { inflight.current--; setPending(inflight.current); });
  };

  const start = async () => {
    setError("");
    try {
      const mimeType = PREFERRED.find((t) => MediaRecorder.isTypeSupported(t)) ?? "";
      stream.current = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      const r = new MediaRecorder(stream.current, mimeType ? { mimeType } : undefined);
      const st = await api<AudioStatus>(`/api/sessions/${sessionId}/audio/start`, {
        method: "POST", json: { source: "browser", content_type: r.mimeType || mimeType || "audio/webm" },
      });
      if (st.received.length) {
        // A capture from an earlier page load was never finished. Recorder output cannot be appended to it.
        r.stream.getTracks().forEach((t) => t.stop());
        cleanup(); setStale(true); return;
      }
      r.ondataavailable = (e) => send(e.data);
      r.start(SLICE_MS);
      rec.current = r;

      ctx.current = new AudioContext();
      const analyser = ctx.current.createAnalyser();
      analyser.fftSize = 512;
      ctx.current.createMediaStreamSource(stream.current).connect(analyser);
      const buf = new Uint8Array(analyser.fftSize);
      const tick = () => {
        analyser.getByteTimeDomainData(buf);
        let peak = 0;
        for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
        setLevel(peak / 128);
        raf.current = requestAnimationFrame(tick);
      };
      tick();
      startedAt.current = performance.now();
      timer.current = window.setInterval(() => setElapsed(runningSeconds()), 250);
      setState("recording");
      onStarted?.();
    } catch (e) {
      cleanup();
      setError((e as Error).message || "Could not start the microphone");
      setState("idle");
    }
  };

  const pause = () => {
    rec.current?.pause();
    accumulated.current = runningSeconds(); startedAt.current = 0;
    setState("paused");
  };
  const resume = () => {
    rec.current?.resume();
    startedAt.current = performance.now();
    setState("recording");
  };
  const stop = async () => {
    const r = rec.current;
    if (!r) return;
    const duration = runningSeconds();
    accumulated.current = duration; startedAt.current = 0;
    setState("finishing");
    await new Promise<void>((res) => { r.onstop = () => res(); r.stop(); });
    cleanup();
    await queue.current;
    try {
      await api(`/api/sessions/${sessionId}/audio/complete`, { method: "POST", json: { total_chunks: nextIndex.current, duration_seconds: duration } });
      setState("done");
      onDone();
    } catch (e) {
      setError((e as Error).message); setState("error");
    }
  };

  return (
    <div className="recorder">
      <div className="clock" aria-live="polite">{fmt(elapsed)}</div>
      <div className="meter" aria-label="Input level"><div style={{ width: `${Math.min(100, level * 140)}%` }} /></div>
      <div className="row">
        {state === "idle" && <button className="primary rec" onClick={start}>● Start recording</button>}
        {state === "recording" && <><button onClick={pause}>Pause</button><button className="danger" onClick={stop}>Stop</button></>}
        {state === "paused" && <><button className="primary" onClick={resume}>Resume</button><button className="danger" onClick={stop}>Stop</button></>}
        {state === "finishing" && <span className="muted">Saving the last {pending} chunk{pending === 1 ? "" : "s"}…</span>}
      </div>
      {(state === "recording" || state === "paused") && pending > 1 && <p className="warn small">Connection slow: {pending} chunks waiting to upload. Keep this page open.</p>}
      {state === "paused" && <p className="muted small">Paused. Nothing is being recorded.</p>}
      {stale && <div className="warn">
        <p>An earlier recording for this session was started but never finished.</p>
        <button className="danger-outline" onClick={async () => {
          await api(`/api/sessions/${sessionId}/audio`, { method: "DELETE" }); setStale(false); start();
        }}>Discard it and record again</button>
      </div>}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
