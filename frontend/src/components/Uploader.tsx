import { useState } from "react";
import { api, ApiError, putChunk, type AudioStatus } from "../api";

const ALLOWED = [".wav", ".mp3", ".m4a"];
const MAX_MINUTES = 60;

function durationOf(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const a = document.createElement("audio");
    const url = URL.createObjectURL(file);
    a.preload = "metadata";
    a.onloadedmetadata = () => { URL.revokeObjectURL(url); resolve(Number.isFinite(a.duration) ? a.duration : null); };
    a.onerror = () => { URL.revokeObjectURL(url); resolve(null); };
    a.src = url;
  });
}

/** REC-04: upload a WAV, MP3 or M4A file, resumable from the chunks the server already holds. */
export default function Uploader({ sessionId, onDone }: { sessionId: string; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const pick = (f: File | null) => {
    setError(""); setProgress(0); setFile(null);
    if (!f) return;
    const ext = f.name.slice(f.name.lastIndexOf(".")).toLowerCase();
    if (!ALLOWED.includes(ext)) { setError("Only WAV, MP3 or M4A files can be uploaded."); return; }
    setFile(f);
  };

  const upload = async () => {
    if (!file) return;
    setBusy(true); setError("");
    try {
      const duration = await durationOf(file);
      if (duration && duration > MAX_MINUTES * 60) throw new Error(`This file is ${Math.round(duration / 60)} minutes long. The limit is ${MAX_MINUTES} minutes.`);
      const st = await api<AudioStatus>(`/api/sessions/${sessionId}/audio/start`, { method: "POST", json: {
        source: "upload", filename: file.name, content_type: file.type || "application/octet-stream",
        total_bytes: file.size, duration_seconds: duration,
      } });
      const size = st.chunk_bytes;
      const total = Math.ceil(file.size / size);
      const have = new Set(st.received);
      let done = have.size;
      setProgress(done / total);
      for (let i = 0; i < total; i++) {
        if (have.has(i)) continue;
        await putChunk(sessionId, i, file.slice(i * size, (i + 1) * size));
        setProgress(++done / total);
      }
      await api(`/api/sessions/${sessionId}/audio/complete`, { method: "POST", json: { total_chunks: total, duration_seconds: duration } });
      onDone();
    } catch (e) {
      const msg = e instanceof ApiError || e instanceof Error ? e.message : String(e);
      setError(`${msg} You can press Upload again to resume.`);
    } finally { setBusy(false); }
  };

  return (
    <div className="uploader">
      <input type="file" accept=".wav,.mp3,.m4a,audio/wav,audio/mpeg,audio/mp4" disabled={busy} onChange={(e) => pick(e.target.files?.[0] ?? null)} />
      {file && <p className="small muted">{file.name} · {(file.size / 1024 / 1024).toFixed(1)} MB</p>}
      {(busy || progress > 0) && <div className="progress"><div style={{ width: `${progress * 100}%` }} /><span>{Math.round(progress * 100)}%</span></div>}
      <button className="primary" disabled={!file || busy} onClick={upload}>{busy ? "Uploading…" : "Upload"}</button>
      {error && <p className="error">{error}</p>}
    </div>
  );
}
