import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import PatientLink from "../components/PatientLink";
import { api, STATUS_LABELS, type ClinicalItem, type Focus, type Segment, type Session, type Vocab } from "../api";
import { useAuth } from "../auth";
import Recorder from "../components/Recorder";
import Uploader from "../components/Uploader";
import Transcript from "../components/Transcript";
import ClinicalContext from "../components/ClinicalContext";
import ReportCard from "../components/ReportCard";

export default function SessionDetail() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const [s, setS] = useState<Session | null>(null);
  const [methods, setMethods] = useState<string[]>(["verbal"]);
  const [method, setMethod] = useState("verbal");
  const [mode, setMode] = useState<"record" | "upload">("record");
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [currentTime, setCurrentTime] = useState(0);
  const [withdrawing, setWithdrawing] = useState<string | null>(null);
  const [items, setItems] = useState<ClinicalItem[]>([]);
  const [focus, setFocus] = useState<Focus>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const segments = useRef<Segment[]>([]);
  const [approval, setApproval] = useState<string | null>(null);
  const [contextKey, setContextKey] = useState("");
  const [params] = useSearchParams();
  const jumpTo = useRef<string | null>(params.get("seg"));
  const audioEl = useRef<HTMLAudioElement | null>(null);
  const pendingSeek = useRef<number | null>(null);

  const load = useCallback(() => api<Session>(`/api/sessions/${id}`).then(setS).catch((e) => setError(e.message)), [id]);
  useEffect(() => { load(); api<Vocab>("/api/vocab").then((v) => setMethods(v.consent_methods)); }, [load]);
  useEffect(() => () => { if (audioUrl) URL.revokeObjectURL(audioUrl); }, [audioUrl]);

  const consent = async (pid: string, status: "given" | "declined") => {
    setError("");
    try { setS(await api<Session>(`/api/sessions/${id}/participants/${pid}/consent`, { method: "PUT", json: { status, method } })); }
    catch (e) { setError((e as Error).message); }
  };
  const loadAudio = async () => {
    try { setAudioUrl(URL.createObjectURL(await api<Blob>(`/api/sessions/${id}/audio`))); }
    catch (e) { setError((e as Error).message); }
  };
  const seek = useCallback((t: number) => {
    const el = audioEl.current;
    if (el && audioUrl) { el.currentTime = t; void el.play(); return; }
    pendingSeek.current = t;
    if (!audioUrl) void loadAudio();
  }, [audioUrl]); // eslint-disable-line react-hooks/exhaustive-deps
  const onAudioReady = () => {
    const el = audioEl.current;
    if (el && pendingSeek.current !== null) { el.currentTime = pendingSeek.current; pendingSeek.current = null; void el.play(); }
  };
  const onSegments = useCallback((segs: Segment[]) => {
    segments.current = segs;
    const seg = jumpTo.current && segs.find((x) => x.id === jumpTo.current);
    if (seg) { jumpTo.current = null; setFocus({ id: "", segment_id: seg.id, source_text: "" }); }
  }, []);
  const focusItem = useCallback((f: Focus) => {
    setFocus(f);
    const seg = f && segments.current.find((x) => x.id === f.segment_id);
    if (seg) seek(seg.start);
  }, [seek]);
  const bump = useCallback(() => setReloadKey((k) => k + 1), []);
  const showSource = useCallback((segmentId: string) => focusItem({ id: "", segment_id: segmentId, source_text: "" }), [focusItem]);
  const afterApproval = useCallback(() => { load(); bump(); }, [load, bump]);
  const withdraw = async (pid: string) => {
    setError("");
    try {
      setS(await api<Session>(`/api/sessions/${id}/withdraw-consent`, { method: "POST", json: { participant_id: pid, method } }));
      setWithdrawing(null); setAudioUrl(null);
    } catch (e) { setError((e as Error).message); }
  };

  if (error && !s) return <p className="error">{error}</p>;
  if (!s) return <p className="muted">Loading…</p>;
  const isClinician = user?.role === "clinician";
  const consentOpen = isClinician && (s.status === "awaiting_consent" || s.status === "ready_to_record");
  const canCapture = isClinician && (s.status === "ready_to_record" || s.status === "recording");
  const canWithdraw = isClinician && ["recording", "processing", "ready_for_review"].includes(s.status);
  const hasTranscriptStage = ["processing", "ready_for_review", "approved"].includes(s.status);

  return (
    <section>
      <Link to="/sessions" className="small">← All sessions</Link>
      <div className="row between">
        <h2>{s.interaction_type}</h2>
        <span className={`status s-${s.status}`}>{STATUS_LABELS[s.status]}</span>
      </div>
      <dl className="meta">
        <div><dt>Department</dt><dd>{s.department}</dd></div>
        <div><dt>Encounter</dt><dd>{s.encounter_reference}</dd></div>
        <div><dt>Created</dt><dd>{new Date(s.created_at).toLocaleString()}</dd></div>
        <div><dt>Session ID</dt><dd className="mono">{s.id.slice(0, 8)}</dd></div>
      </dl>

      <PatientLink sessionId={s.id} canResolve={user?.role === "clinician" || user?.role === "reviewer"} onChanged={load} />

      <div className="card">
        <div className="row between">
          <h3>Consent</h3>
          {(consentOpen || canWithdraw) && <label className="inline small">Method
            <select value={method} onChange={(e) => setMethod(e.target.value)}>{methods.map((m) => <option key={m}>{m}</option>)}</select></label>}
        </div>
        <table className="list plain">
          <tbody>
            {s.participants.map((p) => (
              <tr key={p.id}>
                <td>{p.display_name}</td><td className="muted">{p.role}</td>
                <td><span className={`consent c-${p.consent_status}`}>{p.consent_status}</span>
                  {p.consent_at && <span className="small muted"> · {p.consent_method}, {new Date(p.consent_at).toLocaleTimeString()}</span>}</td>
                <td className="right">{consentOpen && <>
                  <button onClick={() => consent(p.id, "given")} disabled={p.consent_status === "given"}>Consents</button>
                  <button className="danger-outline" onClick={() => consent(p.id, "declined")}>Declines</button></>}
                  {canWithdraw && p.consent_status === "given" && withdrawing !== p.id &&
                    <button className="danger-outline" onClick={() => setWithdrawing(p.id)}>Withdraws consent</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {withdrawing && <div className="confirm">
          <p><strong>{s.participants.find((p) => p.id === withdrawing)?.display_name}</strong> withdraws consent ({method}).
            This permanently deletes the recording, every transcript version and speaker labels for this session.
            The audit log keeps a record that this happened, without any of the content.</p>
          <div className="row"><button className="danger" onClick={() => withdraw(withdrawing)}>Delete recording and transcript</button>
            <button onClick={() => setWithdrawing(null)}>Cancel</button></div>
        </div>}
        {s.status === "consent_declined" && <p className="warn">Consent was declined. This session is kept without any audio.</p>}
        {s.status === "withdrawn" && <p className="warn">Consent was withdrawn after recording. The audio and everything made from it were deleted.</p>}
        {s.status === "awaiting_consent" && <p className="muted small">Recording unlocks once every participant consents.</p>}
      </div>

      {canCapture && (
        <div className="card">
          <div className="tabs">
            <button className={mode === "record" ? "on" : ""} onClick={() => setMode("record")}>Record now</button>
            <button className={mode === "upload" ? "on" : ""} onClick={() => setMode("upload")}>Upload a file</button>
          </div>
          {mode === "record" ? <Recorder sessionId={s.id} onDone={load} onStarted={load} /> : <Uploader sessionId={s.id} onDone={load} />}
        </div>
      )}
      {isClinician && s.status === "awaiting_consent" && (
        <div className="card disabled"><button className="primary rec" disabled>● Start recording</button>
          <span className="muted small"> Waiting for consent from every participant.</span></div>
      )}

      {s.audio?.completed_at && (
        <div className="card">
          <h3>Recording</h3>
          <p className="small muted">{s.audio.source === "upload" ? `Uploaded ${s.audio.filename}` : "Recorded in browser"}
            {s.audio.duration_seconds ? ` · ${Math.round(s.audio.duration_seconds)} s` : ""}
            {s.audio.total_bytes ? ` · ${(s.audio.total_bytes / 1024 / 1024).toFixed(1)} MB` : ""} · encrypted at rest</p>
          {audioUrl ? <audio controls src={audioUrl} ref={audioEl} onLoadedMetadata={onAudioReady}
            onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)} /> : <button onClick={loadAudio}>Play recording</button>}
        </div>
      )}
      {s.audio?.completed_at && hasTranscriptStage && (
        <div className={s.status === "processing" ? "" : "workspace"}>
          <Transcript session={s} canEdit={user?.role === "clinician" || user?.role === "reviewer"} canMapSpeakers={isClinician}
            currentTime={currentTime} onSeek={seek} onStatusChange={load} items={items} focus={focus}
            onSaved={bump} onSegments={onSegments} approval={approval} />
          {s.status !== "processing" && <ClinicalContext session={s} canEdit={user?.role === "clinician" || user?.role === "reviewer"}
            isClinician={isClinician} reloadKey={reloadKey} focus={focus} onFocus={focusItem} onMetadataChange={load} onItems={setItems} approval={approval} onChanged={setContextKey} />}
        </div>
      )}
      {s.audio?.completed_at && (s.status === "ready_for_review" || s.status === "approved") && user && (
        <ReportCard session={s} role={user.role} reloadKey={`${reloadKey}:${contextKey}`} onSource={showSource} onApproval={setApproval} onChange={afterApproval} />
      )}
      {error && <p className="error">{error}</p>}
    </section>
  );
}
