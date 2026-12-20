import { useCallback, useEffect, useState } from "react";
import { api, type ClinicalItem, type ExtractionState, type Focus, type Session } from "../api";
import { AiLabel } from "./Transcript";

type Props = {
  session: Session;
  canEdit: boolean;
  isClinician: boolean;
  reloadKey: number;
  focus: Focus;
  onFocus: (f: Focus) => void;
  onMetadataChange: () => void;
  onItems: (items: ClinicalItem[]) => void;
  approval?: string | null;
  onChanged?: (key: string) => void;
};

const TYPE_ORDER = ["symptom", "condition", "finding", "vital", "medicine", "allergy", "investigation", "procedure"];
const TYPE_LABEL: Record<string, string> = {
  symptom: "Symptoms", condition: "Conditions", finding: "Examination findings", vital: "Vital signs", medicine: "Medicines",
  allergy: "Allergies", investigation: "Investigations", procedure: "Procedures",
};

function measure(i: ClinicalItem) {
  const parts = [];
  if (i.value) parts.push(`${i.value}${i.unit ? ` ${i.unit}` : ""}`);
  if (i.dose) parts.push(i.dose);
  if (i.frequency) parts.push(i.frequency);
  if (i.detail) parts.push(i.detail);
  return parts.join(" · ");
}

function Flags({ i }: { i: ClinicalItem }) {
  return <>
    {i.negated && <span className="flag neg" title="Said to be absent">absent</span>}
    {i.uncertain && <span className="flag unc" title="Said with doubt">uncertain</span>}
    {i.historical && <span className="flag hist" title="In the past, not current">past</span>}
    {i.unit_missing && <span className="flag unit" title="A value was said without its unit">unit not said</span>}
  </>;
}

export default function ClinicalContext({ session, canEdit, isClinician, reloadKey, focus, onFocus, onMetadataChange, onItems, approval, onChanged }: Props) {
  const [state, setState] = useState<ExtractionState | null>(null);
  const [tab, setTab] = useState<"findings" | "actions" | "review">("findings");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState({ text: "", owner: "", due: "" });
  const [correcting, setCorrecting] = useState<string | null>(null);
  const [correction, setCorrection] = useState("");
  const [error, setError] = useState("");
  const base = `/api/sessions/${session.id}/extraction`;

  const load = useCallback(async () => setState(await api<ExtractionState>(base)), [base]);
  useEffect(() => { load().catch((e) => setError(e.message)); }, [load, reloadKey]);
  useEffect(() => { onItems(state ? [...state.findings, ...state.actions] : []); }, [state, onItems]);
  // Tell the report when the clinical context it is drafted from changes (a new run, or a review decision).
  const changeKey = state ? `${state.extraction?.id ?? ""}:${state.open_review}:${state.findings.concat(state.actions).map((i) => i.review_status + i.confirmed + i.owner + i.due + i.text).join("|")}` : "";
  useEffect(() => { if (changeKey) onChanged?.(changeKey); }, [changeKey, onChanged]);
  const working = state?.job?.status === "queued" || state?.job?.status === "running";
  useEffect(() => {
    if (!working) return;
    const poll = setInterval(() => { load().catch(() => {}); }, 2500);
    return () => clearInterval(poll);
  }, [working, load]);

  const act = async (fn: () => Promise<ExtractionState>) => {
    setError("");
    try { setState(await fn()); } catch (e) { setError((e as Error).message); }
  };
  const rerun = async () => {
    setError("");
    try { await api(`${base}/run`, { method: "POST" }); await load(); } catch (e) { setError((e as Error).message); }
  };
  const decide = (decision: "accept" | "keep") => act(async () => {
    const next = await api<ExtractionState>(`${base}/suggestion`, { method: "POST", json: { decision } });
    if (decision === "accept") onMetadataChange();
    return next;
  });
  const review = (id: string, decision: "confirm" | "correct" | "reject", text?: string) =>
    act(() => api(`${base}/items/${id}/review`, { method: "POST", json: { decision, text } })).then(() => setCorrecting(null));
  const confirm = (id: string, confirmed: boolean) => act(() => api(`${base}/items/${id}/confirm`, { method: "POST", json: { confirmed } }));
  const saveAction = (id: string) =>
    act(() => api(`${base}/items/${id}`, { method: "PATCH", json: draft })).then(() => setEditing(null));

  const pick = (i: ClinicalItem) => onFocus({ id: i.id, segment_id: i.segment_id, source_text: i.source_text });
  const editable = canEdit && session.status === "ready_for_review";

  if (!state) return <aside className="card context"><h3>Clinical context</h3><p className="muted small">Loading…</p></aside>;
  const x = state.extraction;
  const all = [...state.findings, ...state.actions];
  const reviewItems = all.filter((i) => i.review_status !== "none");
  const sug = state.suggestion;
  const sugDiffers = sug && (sug.department !== state.metadata.department || sug.interaction_type !== state.metadata.interaction_type);

  const label = (i: ClinicalItem) => (
    <span className={`label ${i.negated ? "negated" : ""} ${i.review_status === "rejected" ? "rejected" : ""}`}>
      {i.review_status === "corrected" && i.corrected_text ? i.corrected_text : i.text}
    </span>
  );

  return (
    <aside className="card context">
      <div className="row between">
        <h3>Clinical context <AiLabel approval={approval} /></h3>
        {x && <span className="small muted">from transcript v{x.transcript_version}</span>}
      </div>
      {working && <div className="working small"><span className="spinner" aria-hidden />
        <div>{state.job?.status === "queued" ? "Waiting to read the transcript…" : "Reading the transcript for findings and actions…"}</div></div>}
      {state.job?.status === "failed" && <p className="warn small">Extraction failed: {state.job.error}
        {editable && <> <button className="link" onClick={rerun}>Try again</button></>}</p>}
      {x?.stale && !working && <div className="warn small stale">
        The transcript was corrected (now v{state.latest_transcript_version}) after this was drafted from v{x.transcript_version}.
        {editable && <> <button className="primary" onClick={rerun}>Update from v{state.latest_transcript_version}</button></>}
      </div>}
      {!x && !working && state.job?.status !== "failed" && <p className="muted small">Nothing extracted yet.</p>}

      {x && <>
        {sug && <div className={`suggest ${sug.decided ? "decided" : ""}`}>
          <div className="small muted">Suggested from the conversation ({Math.round(sug.confidence * 100)}% sure)</div>
          <div><strong>{sug.department}</strong> · {sug.interaction_type}</div>
          {!sugDiffers ? <div className="small ok">Matches the details entered for this session.</div>
            : sug.decided === "kept" ? <div className="small muted">Kept the details entered: {state.metadata.department} · {state.metadata.interaction_type}</div>
            : <>
              <div className="small muted">Entered: {state.metadata.department} · {state.metadata.interaction_type}. The entered details stand unless you accept.</div>
              {editable && isClinician && <div className="row"><button onClick={() => decide("accept")}>Accept suggestion</button>
                <button className="link" onClick={() => decide("keep")}>Keep entered details</button></div>}
            </>}
        </div>}

        <div className="tabs">
          <button className={tab === "findings" ? "on" : ""} onClick={() => setTab("findings")}>Findings <span className="count">{state.findings.length}</span></button>
          <button className={tab === "actions" ? "on" : ""} onClick={() => setTab("actions")}>Actions <span className="count">{state.actions.length}</span></button>
          <button className={tab === "review" ? "on" : ""} onClick={() => setTab("review")}>Review list <span className={`count ${state.open_review ? "open" : ""}`}>{state.open_review}</span></button>
        </div>

        {tab === "findings" && TYPE_ORDER.map((type) => {
          const rows = state.findings.filter((i) => i.type === type);
          if (!rows.length) return null;
          return <div key={type} className="group">
            <div className="group-title">{TYPE_LABEL[type]}</div>
            <ul className="items">
              {rows.map((i) => (
                <li key={i.id} className={`item t-${i.type} ${focus?.id === i.id ? "focused" : ""}`} onClick={() => pick(i)} title={`“${i.source_text}”`}>
                  <div>{label(i)} <span className="small muted">{measure(i)}</span></div>
                  <div className="meta-line"><Flags i={i} />
                    {i.review_status === "open" && <span className="flag rev">to review</span>}
                    {i.text.toLowerCase() !== i.source_text.toLowerCase() && <span className="said">said: “{i.source_text}”</span>}
                    <span className="conf">{Math.round(i.confidence * 100)}%</span></div>
                </li>
              ))}
            </ul>
          </div>;
        })}

        {tab === "actions" && <ul className="items">
          {state.actions.length === 0 && <li className="muted small">No actions were found.</li>}
          {state.actions.map((i) => (
            <li key={i.id} className={`item action ${focus?.id === i.id ? "focused" : ""}`}>
              {editing === i.id ? <div className="edit-action">
                <label>Action<input value={draft.text} onChange={(e) => setDraft({ ...draft, text: e.target.value })} /></label>
                <div className="row">
                  <label>Owner<input value={draft.owner} onChange={(e) => setDraft({ ...draft, owner: e.target.value })} /></label>
                  <label>Due<input value={draft.due} onChange={(e) => setDraft({ ...draft, due: e.target.value })} /></label>
                </div>
                <div className="row"><button className="primary" onClick={() => saveAction(i.id)}>Save</button>
                  <button onClick={() => setEditing(null)}>Cancel</button></div>
              </div> : <div className="action-row">
                <input type="checkbox" checked={i.confirmed} disabled={!editable} title="Confirm this action"
                  onChange={(e) => confirm(i.id, e.target.checked)} />
                <div onClick={() => pick(i)}>
                  <div className={i.confirmed ? "label done" : "label"}>{i.text}</div>
                  <div className="meta-line">
                    <span className={i.owner === "not stated" ? "ns" : ""}>Owner: {i.owner}</span>
                    <span className={i.due === "not stated" ? "ns" : ""}>Due: {i.due}</span>
                    {i.edited && <span className="flag hist">edited</span>}
                    {i.confirmed && <span className="flag ok">confirmed{i.confirmed_by ? ` by ${i.confirmed_by}` : ""}</span>}
                  </div>
                </div>
                {editable && <button className="link small" onClick={() => { setEditing(i.id); setDraft({ text: i.text, owner: i.owner ?? "", due: i.due ?? "" }); }}>Edit</button>}
              </div>}
            </li>
          ))}
        </ul>}

        {tab === "review" && <ul className="items">
          {reviewItems.length === 0 && <li className="muted small">Nothing needs review.</li>}
          {reviewItems.map((i) => (
            <li key={i.id} className={`item review ${i.review_status} ${focus?.id === i.id ? "focused" : ""}`}>
              <div onClick={() => pick(i)}>
                {label(i)} <span className="small muted">{i.type}{measure(i) ? ` · ${measure(i)}` : ""}</span>
                <div className="meta-line"><span className="said">said: “{i.source_text}”</span>
                  {i.review_reasons.map((r) => <span key={r} className="flag rev">{r}</span>)}</div>
              </div>
              {i.review_status === "open" ? (editable && (correcting === i.id ? <div className="row">
                <input value={correction} onChange={(e) => setCorrection(e.target.value)} placeholder="Correct wording" autoFocus />
                <button className="primary" disabled={!correction.trim()} onClick={() => review(i.id, "correct", correction)}>Save</button>
                <button onClick={() => setCorrecting(null)}>Cancel</button>
              </div> : <div className="row">
                <button onClick={() => review(i.id, "confirm")}>Confirm</button>
                <button onClick={() => { setCorrecting(i.id); setCorrection(i.text); }}>Correct</button>
                <button className="danger-outline" onClick={() => review(i.id, "reject")}>Reject</button>
              </div>)) : <div className="small muted">{i.review_status}{i.reviewed_by ? ` by ${i.reviewed_by}` : ""}</div>}
            </li>
          ))}
          {state.open_review > 0 && <li className="hint">The report cannot be approved while items are open.</li>}
        </ul>}

        <p className="hint">{x.engine} · glossary {x.glossary_version}{x.dropped ? ` · ${x.dropped} item(s) dropped because they did not match the transcript` : ""}.
          Every item links to the line it came from: click one to see and hear it.</p>
      </>}
      {error && <p className="error small">{error}</p>}
    </aside>
  );
}
