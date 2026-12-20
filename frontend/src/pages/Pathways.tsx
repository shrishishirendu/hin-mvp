import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, minutes, type AlertStats, type Pathway } from "../api";
import { useAuth } from "../auth";

type Person = { id: string; name: string; role: string };
const EMPTY = { name: "", urgency: "routine", first: "treating_clinician", first_user_id: "", ack_minutes: "60", escalate_to_id: "", rationale: "" };

/** Alert pathways (ESC-02): written by an admin or privacy officer, approved by a clinical reviewer. Plus response
 *  figures per rule for tuning (ESC-03): counts and times only, no patient details. */
export default function Pathways() {
  const { user } = useAuth();
  const [ps, setPs] = useState<Pathway[] | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [stats, setStats] = useState<AlertStats | null>(null);
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<Pathway[]>("/api/alert-pathways").then(setPs).catch((e) => setError(e.message));
    api<AlertStats>("/api/alert-stats").then(setStats).catch(() => {});
  }, []);
  useEffect(() => { load(); api<Person[]>("/api/alert-pathways/people").then(setPeople).catch(() => {}); }, [load]);

  const create = async (e: FormEvent) => {
    e.preventDefault(); if (!form) return; setError("");
    try {
      await api("/api/alert-pathways", { method: "POST", json: { ...form, ack_minutes: Number(form.ack_minutes), first_user_id: form.first === "user" ? form.first_user_id : null } });
      setForm(null); load();
    } catch (err) { setError((err as Error).message); }
  };
  const act = async (p: Pathway, path: string, json: unknown) => {
    setError("");
    try { await api(`/api/alert-pathways/${p.id}/${path}`, { method: "POST", json }); load(); } catch (err) { setError((err as Error).message); }
  };
  const groups: [string, Pathway["status"][]][] = [["Waiting for a clinical reviewer", ["draft"]], ["In use", ["approved"]], ["Retired or rejected", ["retired", "rejected"]]];

  return (
    <section>
      <div className="row between"><h2>Alert pathways</h2>
        {user?.role === "admin" && !form && <button className="primary" onClick={() => setForm(EMPTY)}>Write a pathway</button>}</div>
      <p className="muted small">A pathway says who receives alerts of one urgency and who gets them if nobody acknowledges in time. An admin or privacy officer writes it; it routes nothing until a clinical reviewer approves it. Approving a new pathway retires the old one for that urgency. Until one is approved, alerts wait in the reviewers' queue.</p>
      {form && (
        <form className="card" onSubmit={create}>
          <h3 className="tight">New pathway</h3>
          <div className="grid2">
            <label>Name<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. Urgent alerts, weekdays" /></label>
            <label>For alerts that are<select value={form.urgency} onChange={(e) => setForm({ ...form, urgency: e.target.value })}><option value="routine">Routine</option><option value="urgent">Urgent</option></select></label>
            <label>First to<select value={form.first} onChange={(e) => setForm({ ...form, first: e.target.value })}><option value="treating_clinician">The patient's treating clinician</option><option value="user">A named person</option></select></label>
            {form.first === "user" && <label>Person<select required value={form.first_user_id} onChange={(e) => setForm({ ...form, first_user_id: e.target.value })}>
              <option value="">Choose…</option>{people.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.role})</option>)}</select></label>}
            <label>Escalate after (minutes){form.urgency === "urgent" && <span className="small muted"> at most 60</span>}<input type="number" min="1" value={form.ack_minutes} onChange={(e) => setForm({ ...form, ack_minutes: e.target.value })} /></label>
            <label>Escalate to<select required value={form.escalate_to_id} onChange={(e) => setForm({ ...form, escalate_to_id: e.target.value })}>
              <option value="">Choose…</option>{people.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.role})</option>)}</select></label>
          </div>
          <label>Why this pathway<textarea required minLength={10} value={form.rationale} onChange={(e) => setForm({ ...form, rationale: e.target.value })} /></label>
          <div className="row end"><button type="button" className="link" onClick={() => setForm(null)}>Cancel</button><button className="primary">Send for approval</button></div>
        </form>
      )}
      {error && <p className="error">{error}</p>}
      {ps && groups.map(([title, sts]) => {
        const rs = ps.filter((p) => sts.includes(p.status));
        if (!rs.length) return null;
        return (
          <div key={title} className="card">
            <h3 className="tight">{title}</h3>
            <ul className="rules">{rs.map((p) => (
              <li key={p.id}>
                <div className="row between"><strong>{p.name}</strong><span className="row"><span className={`flag ${p.urgency === "urgent" ? "neg" : "hist"}`}>{p.urgency}</span>
                  <span className={`flag ${p.status === "approved" ? "ok" : p.status === "draft" ? "rev" : "hist"}`}>{p.status}</span></span></div>
                <div>{p.first === "treating_clinician" ? "The patient's treating clinician" : p.first_user} first; if not acknowledged within {minutes(p.ack_minutes)}, {p.escalate_to}.</div>
                <div className="small muted">“{p.rationale}” Written by {p.created_by}{p.decided_by ? `; ${p.status === "rejected" ? "rejected" : "approved"} by ${p.decided_by}` : ""}{p.decision_note ? `: ${p.decision_note}` : ""}</div>
                {p.status === "draft" && user?.role === "reviewer" && (
                  <div className="row">
                    <input aria-label="Note" value={note[p.id] ?? ""} onChange={(e) => setNote({ ...note, [p.id]: e.target.value })} placeholder="Note (required to reject)" />
                    <button className="primary small" onClick={() => act(p, "decide", { decision: "approve", note: note[p.id] || null })}>Approve</button>
                    <button className="small" onClick={() => act(p, "decide", { decision: "reject", note: note[p.id] || null })}>Reject</button>
                  </div>
                )}
                {p.status === "approved" && user?.role !== "clinician" && (
                  <div className="row">
                    <input aria-label="Reason" value={note[p.id] ?? ""} onChange={(e) => setNote({ ...note, [p.id]: e.target.value })} placeholder="Reason to retire" />
                    <button className="small" disabled={(note[p.id] ?? "").trim().length < 3} onClick={() => act(p, "retire", { note: note[p.id] })}>Retire</button>
                  </div>
                )}
              </li>))}
            </ul>
          </div>
        );
      })}
      {stats && (
        <div className="card">
          <h3 className="tight">How alerts were handled</h3>
          <p className="small muted">For tuning rules and pathways. Counts and times only.</p>
          {stats.by_rule.length === 0 ? <p className="muted small">No alerts yet.</p> : (
            <table className="list plain small">
              <thead><tr><th>Raised by</th><th>Alerts</th><th>Escalated</th><th>Median time to acknowledge</th><th>Closed</th><th>False alarms</th><th>Outcomes</th></tr></thead>
              <tbody>{stats.by_rule.map((r) => (
                <tr key={r.rule_id ?? "red"}><td>{r.name}</td><td>{r.alerts}</td><td>{r.escalated}</td><td>{r.median_ack_minutes != null ? `${r.median_ack_minutes} min` : "–"}</td>
                  <td>{r.closed}</td><td>{r.false_alarm_rate != null ? `${Math.round(r.false_alarm_rate * 100)}%` : "–"}</td>
                  <td>{Object.entries(r.outcomes).map(([k, n]) => `${stats.outcomes[k]}: ${n}`).join("; ") || "–"}</td></tr>))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}
