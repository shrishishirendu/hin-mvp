import { useCallback, useEffect, useState } from "react";
import { api, clock, download, type ReportState, type Session } from "../api";

type Props = {
  session: Session;
  role: string;
  reloadKey: string;
  onSource: (segmentId: string) => void;
  onApproval: (line: string | null) => void;
  onChange: () => void;
};

const STEPS = [["draft", "Draft"], ["in_review", "In review"], ["approved", "Approved"]] as const;

export default function ReportCard({ session, role, reloadKey, onSource, onApproval, onChange }: Props) {
  const [state, setState] = useState<ReportState | null>(null);
  const [revision, setRevision] = useState<number | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [amending, setAmending] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const base = `/api/sessions/${session.id}/report`;

  const load = useCallback(async () => {
    const next = await api<ReportState>(`${base}${revision ? `?revision=${revision}` : ""}`);
    setState(next);
  }, [base, revision]);
  useEffect(() => { load().catch((e) => setError(e.message)); }, [load, reloadKey]);
  useEffect(() => {
    const approvedRev = state?.revisions.filter((r) => r.status === "approved").pop();
    onApproval(approvedRev ? `Approved by ${approvedRev.approved_by}` : null);
  }, [state, onApproval]);
  // The first draft appears a few seconds after the clinical context; keep looking until it does.
  useEffect(() => {
    if (state?.report) return;
    const poll = setInterval(() => { load().catch(() => {}); }, 3000);
    return () => clearInterval(poll);
  }, [state?.report, load]);

  const run = async (fn: () => Promise<ReportState>, after?: () => void) => {
    setBusy(true); setError("");
    try { setState(await fn()); after?.(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const post = (path: string, json?: unknown) => api<ReportState>(`${base}/${path}`, { method: "POST", json });

  if (!state) return <div className="card"><h3>Report</h3><p className="muted small">Loading…</p></div>;
  const r = state.report;
  const latest = !revision || revision === state.revisions[state.revisions.length - 1]?.revision;
  const editable = latest && !!r && (r.status === "draft" || r.status === "in_review") && (role === "clinician" || role === "reviewer");
  const step = r ? STEPS.findIndex(([k]) => k === (r.status === "superseded" ? "approved" : r.status)) : -1;
  const approveBlock = !r ? "" : r.status !== "in_review" ? "Send it for review first."
    : state.open_review ? `${state.open_review} item(s) on the review list are still open.` : r.stale ? "Regenerate the draft first: the clinical context changed." : "";

  return (
    <div className="card report">
      <div className="row between">
        <h3>Report</h3>
        <div className="row">
          {state.revisions.length > 1 && <label className="inline small">Revision
            <select value={r?.revision ?? ""} onChange={(e) => { const v = Number(e.target.value); setRevision(v === state.revisions[state.revisions.length - 1].revision ? null : v); }}>
              {state.revisions.map((v) => <option key={v.revision} value={v.revision}>{v.revision} · {v.status.replace("_", " ")}</option>)}
            </select></label>}
          {r && <button onClick={() => download(`${base}/pdf?revision=${r.revision}`, "report.pdf").catch((e) => setError(e.message))}>Download PDF</button>}
        </div>
      </div>
      {!r && <div className="working small"><span className="spinner" aria-hidden /><div>The draft is written once the clinical context is ready…</div></div>}
      {r && <>
        <ol className="steps">{STEPS.map(([k, label], i) => <li key={k} className={i < step ? "done" : i === step ? "on" : ""}>{label}</li>)}</ol>
        {r.ai_draft ? <div className="ai-banner"><strong>AI draft.</strong> Generated from the transcript and clinical context. Not a clinical record until a reviewer approves it.</div>
          : <div className="approved-banner">{r.approval}</div>}
        {r.amendment_reason && <p className="small muted">Amendment to revision {r.revision - 1}: {r.amendment_reason}</p>}
        {r.stale && editable && <div className="warn small row between"><span>The clinical context changed since this draft was written.</span>
          <button className="primary" disabled={busy} onClick={() => run(() => post("generate"))}>Regenerate draft</button></div>}

        <dl className="report-head">{Object.entries(state.header).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
          <div><dt>Approval</dt><dd>{r.approval ?? (r.status === "in_review" ? `In review${r.submitted_by ? `, sent by ${r.submitted_by}` : ""}` : "Draft, not approved")}</dd></div></dl>

        {r.sections.map((sec) => (
          <section key={sec.key} className="rsec">
            <h4>{sec.title}</h4>
            {sec.bullets.length === 0 ? <p className="muted small">{sec.none}</p> : <ul>
              {sec.bullets.map((b) => (
                <li key={b.id}>
                  {editing === b.id ? <div className="edit">
                    <textarea rows={2} value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus />
                    <div className="row"><button className="primary" disabled={busy || !draft.trim()}
                      onClick={() => run(() => api(`${base}/bullets/${b.id}`, { method: "PATCH", json: { text: draft } }), () => setEditing(null))}>Save</button>
                      <button onClick={() => setEditing(null)}>Cancel</button></div>
                  </div> : <>
                    <span>{b.text}</span>{" "}
                    {b.sources.map((src) => <button key={src.segment_id} className="src" title="Show and play this line" onClick={() => onSource(src.segment_id)}>▶ {clock(src.start)}</button>)}
                    {b.edited && <span className="flag hist">edited</span>}
                    {editable && <button className="link small" onClick={() => { setEditing(b.id); setDraft(b.text); }}>Edit</button>}
                  </>}
                </li>
              ))}
            </ul>}
          </section>
        ))}
        <p className="hint">{r.engine} · from transcript v{r.transcript_version}{r.dropped ? ` · ${r.dropped} generated line(s) left out because they had no source` : ""}</p>

        {latest && <div className="row report-actions">
          {editable && r.status === "draft" && !r.stale && <button className="link" disabled={busy} onClick={() => run(() => post("generate"))}>Regenerate</button>}
          {editable && r.status === "draft" && role === "clinician" && <button className="primary" disabled={busy} onClick={() => run(() => post("submit"))}>Send for review</button>}
          {editable && role === "reviewer" && <button className="primary" disabled={busy || !!approveBlock} title={approveBlock}
            onClick={() => run(() => post("approve"), onChange)}>Approve report</button>}
          {editable && role === "reviewer" && approveBlock && <span className="small muted">{approveBlock}</span>}
          {editable && role === "clinician" && r.status === "in_review" && <span className="small muted">Waiting for the clinical reviewer to approve.</span>}
          {r.status === "approved" && (role === "clinician" || role === "reviewer") && (amending ? <div className="amend">
            <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason for the amendment" autoFocus />
            <button className="primary" disabled={busy || reason.trim().length < 3} onClick={() => run(() => post("amend", { reason }), () => { setAmending(false); setReason(""); })}>Start amendment</button>
            <button onClick={() => setAmending(false)}>Cancel</button>
          </div> : <button onClick={() => setAmending(true)}>Amend…</button>)}
        </div>}
      </>}
      {error && <p className="error small">{error}</p>}
    </div>
  );
}
