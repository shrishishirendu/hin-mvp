import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type AlertDetail as Detail } from "../api";
import EmergencyGuidance from "../components/EmergencyGuidance";

const at = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const EVENT: Record<string, string> = { raised: "Raised", routed: "Sent", escalated: "Escalated", acknowledged: "Acknowledged", closed: "Closed", flag_cleared: "Readings settled" };

/** One alert (ESC-01): what changed, when, the evidence and its limits; then acknowledge and record the outcome (ESC-03). */
export default function AlertDetail() {
  const { id } = useParams();
  const [a, setA] = useState<Detail | null>(null);
  const [outcome, setOutcome] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(() => api<Detail>(`/api/alerts/${id}`).then(setA).catch((e) => setError(e.message)), [id]);
  useEffect(() => { load(); }, [load]);
  const act = async (path: string, json: unknown) => {
    setError("");
    try { await api(`/api/alerts/${id}/${path}`, { method: "POST", json }); load(); } catch (e) { setError((e as Error).message); }
  };
  if (!a) return error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>;

  return (
    <section>
      <p className="small"><Link to="/alerts">← Alerts</Link></p>
      <div className="row between">
        <h2 className="tight">{a.title}</h2>
        <div className="row"><span className={`flag ${a.urgency === "urgent" ? "neg" : "hist"}`}>{a.urgency}</span>
          <span className={`flag ${a.status === "closed" ? "ok" : a.status === "acknowledged" ? "rev" : "neg"}`}>{a.status}</span></div>
      </div>
      {a.patient && <p>Patient: <Link to={`/patients/${a.patient.id}`}>{a.patient.name}</Link> <span className="muted small">{a.patient.mrn}</span></p>}

      <div className="card deviation">
        <h3 className="tight">What changed</h3>
        <p>{a.what_changed}</p>
        <p className="small">When: {a.first_at === a.last_at ? at(a.first_at) : `${at(a.first_at)} to ${at(a.last_at)}`}. Alert raised {at(a.created_at)}.</p>
        {a.rule && <p className="small">Rule: {a.rule.description}. <span className="muted">“{a.rule.rationale}”</span></p>}
        {a.flag_cleared_at && <p className="small">Since then the readings no longer meet the rule ({at(a.flag_cleared_at)}). The alert stays open until someone records an outcome.</p>}
      </div>

      {a.guidance && <EmergencyGuidance g={a.guidance} forClinician />}

      <div className="card">
        <h3 className="tight">Evidence</h3>
        <table className="list plain small">
          <thead><tr><th>Taken</th><th>Reading</th><th>Source</th></tr></thead>
          <tbody>{a.evidence.map((e) => <tr key={e.id}><td>{at(e.at)}</td><td><strong>{e.value}</strong> {e.unit}</td><td>{e.source}{e.device ? ` (${e.device})` : ""}</td></tr>)}</tbody>
        </table>
        {a.baseline && <p className="small">Patient's baseline then: {Object.entries(a.baseline).filter(([k]) => !["n", "low", "high"].includes(k)).map(([k, v]) => `${k === "value" ? "" : `${k} `}${v}`).join(", ")} (from {String(a.baseline.n)} readings).</p>}
        <h4 className="tight">Limits</h4>
        <ul className="small limits">{a.limits.map((l) => <li key={l}>{l}</li>)}</ul>
        <p className="small muted">This is a prompt to look, not a diagnosis.</p>
      </div>

      <div className="card">
        <h3 className="tight">Who has it</h3>
        <p>{a.assigned_to ? <>With <strong>{a.assigned_to}</strong>{a.level === 2 ? " (escalated)" : ""}.</> : <span className="flag rev">Waiting in the reviewers' queue</span>}
          {a.status === "open" && a.ack_due_at && <> Acknowledge by {at(a.ack_due_at)}{a.overdue ? <span className="chg"> (overdue)</span> : ""}.</>}</p>
        <p className="small muted">{a.routing_note}.{a.pathway ? ` If not acknowledged in time it goes to ${a.pathway.escalate_to}.` : ""}</p>
        <ol className="events small">{a.events.map((e, i) => (
          <li key={i}><span className="muted">{at(e.at)}</span> <strong>{EVENT[e.kind] ?? e.kind}</strong>{e.to ? ` to ${e.to}` : ""}{e.by ? ` by ${e.by}` : ""}{e.note ? `: ${e.note}` : ""}</li>))}
        </ol>
      </div>

      {a.can_act ? (
        <div className="card">
          <h3 className="tight">Respond</h3>
          {a.status === "open" && <div className="row"><button className="primary" onClick={() => act("acknowledge", {})}>Acknowledge: I'm looking at it</button>
            <span className="small muted">Stops escalation and moves it to you.</span></div>}
          <div className="grid2">
            <label>Outcome<select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
              <option value="">Choose…</option>{Object.entries(a.outcomes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label>What was done<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Phoned patient, GP review booked Monday" /></label>
          </div>
          <div className="row end"><button disabled={!outcome || note.trim().length < 3} onClick={() => act("close", { outcome, note })}>Close alert</button></div>
        </div>
      ) : (
        <div className="card"><h3 className="tight">Outcome</h3><p><strong>{a.outcome_label}</strong>: {a.outcome_note}</p>
          <p className="small muted">Closed by {a.closed_by} {a.closed_at && at(a.closed_at)}. Acknowledged by {a.acknowledged_by} {a.acknowledged_at && at(a.acknowledged_at)}.</p></div>
      )}
      {error && <p className="error">{error}</p>}
    </section>
  );
}
