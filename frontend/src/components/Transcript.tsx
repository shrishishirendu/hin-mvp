import { useCallback, useEffect, useMemo, useState } from "react";
import { api, clock, type Session, type Segment, type TranscriptState } from "../api";

type Props = {
  session: Session;
  canEdit: boolean;
  canMapSpeakers: boolean;
  currentTime: number;
  onSeek: (seconds: number) => void;
  onStatusChange: () => void;
};

const speakerNumber = (label: string) => label.replace(/^S/, "");

export default function Transcript({ session, canEdit, canMapSpeakers, currentTime, onSeek, onStatusChange }: Props) {
  const [state, setState] = useState<TranscriptState | null>(null);
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(Date.now());

  const load = useCallback(async (version: number | null = viewVersion) => {
    const q = version ? `?version=${version}` : "";
    const next = await api<TranscriptState>(`/api/sessions/${session.id}/transcript${q}`);
    setState(next);
    return next;
  }, [session.id, viewVersion]);

  useEffect(() => { load().catch((e) => setError(e.message)); }, [load]);

  // While the engine works, poll and keep a running clock so the page visibly moves.
  const working = state?.job?.status === "queued" || state?.job?.status === "running";
  useEffect(() => {
    if (!working) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const poll = setInterval(async () => {
      try {
        const next = await load(null);
        if (next.job?.status === "done" || next.job?.status === "failed") onStatusChange();
      } catch { /* keep polling */ }
    }, 3000);
    return () => { clearInterval(tick); clearInterval(poll); };
  }, [working, load, onStatusChange]);

  const t = state?.transcript ?? null;
  const isLatest = !!t && t.version === state?.latest_version;
  const labels = useMemo(() => [...new Set((t?.segments ?? []).map((s) => s.speaker))].sort(), [t]);
  const nameOf = (label: string) => {
    const pid = state?.speakers[label];
    const p = session.participants.find((x) => x.id === pid);
    return p ? `${p.display_name} (${p.role})` : `Speaker ${speakerNumber(label)}`;
  };
  const playing = t?.segments.find((s) => currentTime >= s.start && currentTime < s.end)?.id;

  const save = async (seg: Segment) => {
    if (!t) return;
    setBusy(true); setError("");
    try {
      await api(`/api/sessions/${session.id}/transcript`, { method: "PUT", json: { base_version: t.version, edits: [{ segment_id: seg.id, text: draft }] } });
      setEditing(null); setViewVersion(null); await load(null);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const mapSpeaker = async (label: string, participantId: string) => {
    setError("");
    try {
      const speakers = await api<Record<string, string>>(`/api/sessions/${session.id}/speakers`, { method: "PUT", json: { assignments: { [label]: participantId || null } } });
      setState((s) => (s ? { ...s, speakers } : s));
    } catch (e) { setError((e as Error).message); }
  };
  const retry = async () => {
    setError("");
    try { await api(`/api/sessions/${session.id}/transcript/retry`, { method: "POST" }); await load(null); }
    catch (e) { setError((e as Error).message); }
  };

  if (!state) return <div className="card"><h3>Transcript</h3><p className="muted">Loading…</p></div>;
  const job = state.job;

  if (!t) {
    const since = job?.started_at ?? job?.created_at;
    return (
      <div className="card">
        <h3>Transcript</h3>
        {working && <div className="working">
          <span className="spinner" aria-hidden />
          <div>
            <div>{job?.status === "queued" ? "Waiting for the speech engine…" : "Transcribing and separating speakers…"}</div>
            <div className="small muted">
              {since ? `${clock((now - new Date(since).getTime()) / 1000)} elapsed` : ""}
              {job?.audio_seconds ? ` · ${clock(job.audio_seconds)} of audio` : ""}
              {job?.engine ? ` · ${job.engine}` : ""}
            </div>
          </div>
        </div>}
        {job?.status === "failed" && <div className="warn">
          Transcription failed: {job.error}
          {canMapSpeakers && <div className="row"><button onClick={retry}>Try again</button></div>}
        </div>}
        {!job && <p className="muted small">No transcription has been started for this recording.</p>}
        {error && <p className="error">{error}</p>}
      </div>
    );
  }

  const took = job?.started_at && job.finished_at ? (new Date(job.finished_at).getTime() - new Date(job.started_at).getTime()) / 1000 : null;

  return (
    <div className="card transcript">
      <div className="row between">
        <h3>Transcript</h3>
        <label className="inline small">Version
          <select value={t.version} onChange={(e) => { const v = Number(e.target.value); setViewVersion(v === state.latest_version ? null : v); setEditing(null); }}>
            {state.versions.map((v) => <option key={v.version} value={v.version}>
              {v.version} · {v.source === "asr" ? "speech engine" : `corrected by ${v.created_by ?? "someone"}`}
            </option>)}
          </select>
        </label>
      </div>
      <p className="small muted">
        <span className={`flagcount ${t.flagged_count ? "has" : ""}`}>{t.flagged_count} flagged for checking</span>
        {" · "}{t.engine}{took !== null && job?.audio_seconds ? ` · ${clock(job.audio_seconds)} of audio transcribed in ${clock(took)}` : ""}
        {" · "}glossary {t.glossary_version}
      </p>
      {!isLatest && <p className="warn small">You are looking at an earlier version. Corrections are made on the latest one.</p>}

      <div className="speakers">
        {labels.map((label) => (
          <label key={label} className="inline small">
            <span className={`spk spk-${speakerNumber(label)}`}>Speaker {speakerNumber(label)}</span>
            {canMapSpeakers ? (
              <select value={state.speakers[label] ?? ""} onChange={(e) => mapSpeaker(label, e.target.value)}>
                <option value="">Not assigned</option>
                {session.participants.map((p) => <option key={p.id} value={p.id}>{p.display_name} ({p.role})</option>)}
              </select>
            ) : <span>{nameOf(label)}</span>}
          </label>
        ))}
        <span className="hint">Speakers are told apart by voice only. A clinician says who each one is; the system never guesses identity.</span>
      </div>

      <ol className="segments">
        {t.segments.map((seg) => (
          <li key={seg.id} className={`seg ${seg.id === playing ? "playing" : ""} ${seg.unclear ? "unclear" : ""}`}>
            <button className="ts" onClick={() => onSeek(seg.start)} title="Play from here">▶ {clock(seg.start)}</button>
            <div className="body">
              <div className="who small"><span className={`spk spk-${speakerNumber(seg.speaker)}`}>{nameOf(seg.speaker)}</span>
                {seg.edited && <span className="pill">corrected</span>}</div>
              {editing === seg.id ? (
                <div className="edit">
                  <textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={2} autoFocus />
                  <div className="row">
                    <button className="primary" disabled={busy || !draft.trim()} onClick={() => save(seg)}>Save as version {t.version + 1}</button>
                    <button onClick={() => setEditing(null)}>Cancel</button>
                  </div>
                </div>
              ) : (
                <p className="text" onClick={() => onSeek(seg.start)}>
                  {seg.unclear ? <em title="The speech engine could not make this out. Listen and correct it.">[unclear]</em>
                    : seg.words.length ? seg.words.map((w, i) => (
                      <span key={i} className={w.p < state.low_confidence ? "low" : undefined}
                        title={w.p < state.low_confidence ? `Low confidence (${Math.round(w.p * 100)}%)` : undefined}>{w.text} </span>
                    )) : seg.text}
                </p>
              )}
            </div>
            {canEdit && isLatest && editing !== seg.id && session.status === "ready_for_review" &&
              <button className="link small" onClick={() => { setEditing(seg.id); setDraft(seg.unclear ? "" : seg.text); }}>Correct</button>}
          </li>
        ))}
      </ol>
      {error && <p className="error">{error}</p>}
    </div>
  );
}
