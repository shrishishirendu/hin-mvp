import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, type MonitorRule } from "../api";
import { useAuth } from "../auth";

const CODES: Record<string, string> = { bp: "Blood pressure (mmHg)", hr: "Heart rate (bpm)", temp: "Temperature (°C)", spo2: "Oxygen saturation (%)",
  rr: "Respiratory rate (/min)", weight: "Weight (kg)", glucose: "Blood glucose (mmol/L)" };
const EMPTY = { name: "", code: "bp", part: "systolic", kind: "above", amount: "", amount_unit: "value", consecutive: "2", within_days: "14", rationale: "", urgency: "routine" };

/** Deviation rules (MON-03): written by a clinician, approved by a reviewer, never edited once approved. */
export default function Rules() {
  const { user } = useAuth();
  const [rules, setRules] = useState<MonitorRule[] | null>(null);
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = useCallback(() => api<MonitorRule[]>("/api/monitor-rules").then(setRules).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  const create = async (e: FormEvent) => {
    e.preventDefault(); if (!form) return; setError("");
    try {
      await api("/api/monitor-rules", { method: "POST", json: { ...form, part: form.code === "bp" ? form.part : null, amount: Number(form.amount),
        consecutive: Number(form.consecutive), within_days: Number(form.within_days), amount_unit: ["above", "below"].includes(form.kind) ? "value" : form.amount_unit } });
      setForm(null); load();
    } catch (err) { setError((err as Error).message); }
  };
  const act = async (r: MonitorRule, path: string, json: unknown) => {
    setError("");
    try { await api(`/api/monitor-rules/${r.id}/${path}`, { method: "POST", json }); load(); } catch (err) { setError((err as Error).message); }
  };

  const groups: [string, MonitorRule["status"][]][] = [["Waiting for a reviewer", ["draft"]], ["Approved: these can raise flags", ["approved"]], ["Retired or rejected", ["retired", "rejected"]]];
  return (
    <section>
      <div className="row between"><h2>Deviation rules</h2>
        {user?.role === "clinician" && !form && <button className="primary" onClick={() => setForm(EMPTY)}>Write a rule</button>}</div>
      <p className="muted small">Each flag sends an alert of the rule's urgency by the approved <a href="/pathways">pathway</a>. A reading can only be flagged by a rule a clinician wrote and a different person, a clinical reviewer, approved. Readings with a data-quality issue are never used. Approved rules are not edited: retire one and write a new one.</p>
      {form && (
        <form className="card" onSubmit={create}>
          <h3 className="tight">New rule</h3>
          <div className="grid2">
            <label>Name<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. Home BP persistently high" /></label>
            <label>Measure<select value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })}>{Object.entries(CODES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            {form.code === "bp" && <label>Part<select value={form.part} onChange={(e) => setForm({ ...form, part: e.target.value })}><option value="systolic">Systolic</option><option value="diastolic">Diastolic</option></select></label>}
            <label>Condition<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="above">At or above a value</option><option value="below">At or below a value</option>
              <option value="rise">Rise from the patient's baseline</option><option value="fall">Fall from the patient's baseline</option></select></label>
            <label>Amount<input required type="number" step="any" min="0" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></label>
            {["rise", "fall"].includes(form.kind) && <label>Amount in<select value={form.amount_unit} onChange={(e) => setForm({ ...form, amount_unit: e.target.value })}>
              <option value="value">The measure's unit</option><option value="percent">Percent</option></select></label>}
            <label>Readings in a row<input type="number" min="1" max="20" value={form.consecutive} onChange={(e) => setForm({ ...form, consecutive: e.target.value })} /></label>
            <label>Alert urgency<select value={form.urgency} onChange={(e) => setForm({ ...form, urgency: e.target.value })}>
              <option value="routine">Routine</option><option value="urgent">Urgent</option></select></label>
            <label>Within days<input type="number" min="1" max="90" value={form.within_days} onChange={(e) => setForm({ ...form, within_days: e.target.value })} /></label>
          </div>
          <label>Clinical rationale<textarea required minLength={10} value={form.rationale} onChange={(e) => setForm({ ...form, rationale: e.target.value })} /></label>
          <div className="row end"><button type="button" className="link" onClick={() => setForm(null)}>Cancel</button><button className="primary">Send for approval</button></div>
        </form>
      )}
      {error && <p className="error">{error}</p>}
      {rules && groups.map(([title, sts]) => {
        const rs = rules.filter((r) => sts.includes(r.status));
        if (!rs.length) return null;
        return (
          <div key={title} className="card">
            <h3 className="tight">{title}</h3>
            <ul className="rules">{rs.map((r) => (
              <li key={r.id}>
                <div className="row between"><strong>{r.name}</strong><span className="row"><span className={`flag ${r.urgency === "urgent" ? "neg" : "hist"}`}>{r.urgency}</span><span className={`flag ${r.status === "approved" ? "ok" : r.status === "draft" ? "rev" : "hist"}`}>{r.status}</span></span></div>
                <div>{r.description}.</div>
                <div className="small muted">“{r.rationale}” Written by {r.created_by}{r.decided_by ? `; ${r.status === "rejected" ? "rejected" : "approved"} by ${r.decided_by}` : ""}{r.decision_note ? `: ${r.decision_note}` : ""}{r.patient_id ? " · for one patient" : " · all patients"}</div>
                {r.status === "draft" && user?.role === "reviewer" && (
                  <div className="row">
                    <input aria-label="Note" value={note[r.id] ?? ""} onChange={(e) => setNote({ ...note, [r.id]: e.target.value })} placeholder="Note (required to reject)" />
                    <button className="primary small" onClick={() => act(r, "decide", { decision: "approve", note: note[r.id] || null })}>Approve</button>
                    <button className="small" onClick={() => act(r, "decide", { decision: "reject", note: note[r.id] || null })}>Reject</button>
                  </div>
                )}
                {r.status === "approved" && (
                  <div className="row">
                    <input aria-label="Reason" value={note[r.id] ?? ""} onChange={(e) => setNote({ ...note, [r.id]: e.target.value })} placeholder="Reason to retire" />
                    <button className="small" disabled={(note[r.id] ?? "").trim().length < 3} onClick={() => act(r, "retire", { note: note[r.id] })}>Retire</button>
                  </div>
                )}
              </li>))}
            </ul>
          </div>
        );
      })}
    </section>
  );
}
