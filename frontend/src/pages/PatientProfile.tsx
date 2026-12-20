import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api, dob, patientName, sourceHref, STATUS_LABELS, type Fact, type PatientProfile as Profile, type Reading, type SourceRef,
  type TimelineEntry, type Guidance } from "../api";
import EmergencyGuidance from "../components/EmergencyGuidance";
import { useAuth } from "../auth";
import Monitoring from "../components/Monitoring";

type Tab = "timeline" | "monitoring" | "lists" | "readings";
const when = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
const SOURCE_CLASS: Record<string, string> = { clinician_verified: "ok", patient_reported: "hist", device: "unc", imported: "unit" };
const LABEL_CLASS = (l: string) => l.startsWith("Clinician") ? "ok" : l === "Device" ? "unc" : l === "Imported" ? "unit" : "hist";
const KIND_LABEL: Record<string, string> = { encounter: "Encounter", report: "Report", medicine: "Medicine", allergy: "Allergy", reading: "Reading" };

function Source({ s }: { s: SourceRef }) {
  if (!s) return <span className="small muted">Entered by a clinician</span>;
  if (!s.visible) return <span className="small muted">From an encounter not shared with you</span>;
  return <Link className="small" to={sourceHref(s)!}>{s.quote ? `“${s.quote}”` : "Open the encounter"} ↗</Link>;
}

export default function PatientProfile() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const isClinician = user?.role === "clinician";
  const [p, setP] = useState<Profile | null>(null);
  const [tl, setTl] = useState<TimelineEntry[] | null>(null);
  const [tab, setTab] = useState<Tab>("timeline");
  const [kinds, setKinds] = useState<string[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api<Profile>(`/api/patients/${id}`).then(setP).catch((e) => setError(e.message));
    api<{ entries: TimelineEntry[] }>(`/api/patients/${id}/timeline`).then((r) => setTl(r.entries)).catch((e) => setError(e.message));
  }, [id]);
  useEffect(() => { load(); }, [load]);

  if (error && !p) return <p className="error">{error}</p>;
  if (!p || !tl) return <p className="muted">Loading…</p>;
  const pt = p.patient;
  const shown = tl.filter((e) => kinds.length === 0 || kinds.includes(e.kind));
  const activeMeds = p.medicines.filter((m) => m.status === "active");

  return (
    <section className="profile">
      <Link to="/patients" className="small">← All patients</Link>
      <div className="row between">
        <h2>{patientName(pt)}</h2>
        <span className="pill">Synthetic</span>
      </div>
      <dl className="meta">
        <div><dt>MRN</dt><dd className="mono">{pt.mrn}</dd></div>
        <div><dt>Born</dt><dd>{dob(pt.date_of_birth)}</dd></div>
        {pt.sex && <div><dt>Sex</dt><dd>{pt.sex}</dd></div>}
        <div><dt>Encounters</dt><dd>{p.encounters.length}</dd></div>
        <div><dt>Allergies</dt><dd>{p.allergies.filter((a) => a.status === "active").map((a) => a.name).join(", ") || "None recorded"}</dd></div>
        <div><dt>Current medicines</dt><dd>{activeMeds.map((m) => m.name).join(", ") || "None recorded"}</dd></div>
      </dl>
      <p className="small muted">Only approved reports and clinicians' entries change this profile. Every entry links to where it came from.</p>

      <div className="tabs">
        <button className={tab === "timeline" ? "on" : ""} onClick={() => setTab("timeline")}>Timeline <span className="count">{tl.length}</span></button>
        <button className={tab === "monitoring" ? "on" : ""} onClick={() => setTab("monitoring")}>Monitoring</button>
        <button className={tab === "lists" ? "on" : ""} onClick={() => setTab("lists")}>Medicines and allergies</button>
        <button className={tab === "readings" ? "on" : ""} onClick={() => setTab("readings")}>Readings <span className="count">{p.readings.length}</span></button>
      </div>

      {tab === "timeline" && (
        <div className="card">
          <div className="row chips">
            {Object.keys(KIND_LABEL).map((k) => (
              <button key={k} className={`chip ${kinds.includes(k) ? "on" : ""}`}
                onClick={() => setKinds((ks) => ks.includes(k) ? ks.filter((x) => x !== k) : [...ks, k])}>{KIND_LABEL[k]}</button>
            ))}
            {kinds.length > 0 && <button className="link small" onClick={() => setKinds([])}>Show all</button>}
          </div>
          <ol className="timeline">
            {shown.map((e, i) => (
              <li key={i} className={`t-${e.kind}`}>
                <div className="t-when">{e.kind === "reading" || e.kind === "encounter" ? when(e.at) : day(e.at)}</div>
                <div className="t-body">
                  <div><span className={`kind k-${e.kind}`}>{KIND_LABEL[e.kind]}</span> <strong>{e.title}</strong>
                    {e.source_label && <> <span className={`flag ${LABEL_CLASS(e.source_label)}`}>{e.source_label}</span></>}
                    {e.unit_assumed && <> <span className="flag unit">unit not said</span></>}
                    {e.kind === "encounter" && e.status && <> <span className="small muted">{STATUS_LABELS[e.status as keyof typeof STATUS_LABELS] ?? e.status}{e.report_status ? `, report ${e.report_status.replace("_", " ")}` : ""}</span></>}
                  </div>
                  <div className="t-src">
                    {e.kind === "encounter" || e.kind === "report"
                      ? (e.source?.visible ? <Link className="small" to={`/sessions/${e.source.session_id}`}>Open the encounter ↗</Link> : <span className="small muted">Not shared with you</span>)
                      : e.source ? <Source s={e.source} /> : <span className="small muted">Clinician entry</span>}
                    {e.note && <span className="small muted"> · {e.note}</span>}
                    {e.by && <span className="small muted"> · {e.by}</span>}
                    {e.device && <span className="small muted"> · {e.device}</span>}
                  </div>
                </div>
              </li>
            ))}
            {shown.length === 0 && <li className="muted">Nothing yet.</li>}
          </ol>
        </div>
      )}

      {tab === "monitoring" && <Monitoring patientId={id} canEdit={isClinician} onChanged={load} />}

      {tab === "lists" && <>
        <FactList title="Medicines" kind="medicine" items={p.medicines} patientId={id} canEdit={isClinician} onChanged={load} />
        <FactList title="Allergies" kind="allergy" items={p.allergies} patientId={id} canEdit={isClinician} onChanged={load} />
      </>}

      {tab === "readings" && <Readings p={p} patientId={id} canEdit={isClinician} onChanged={load} />}
    </section>
  );
}

function FactList({ title, kind, items, patientId, canEdit, onChanged }:
  { title: string; kind: "medicine" | "allergy"; items: Fact[]; patientId: string; canEdit: boolean; onChanged: () => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", dose: "", frequency: "", reaction: "", note: "" });
  const [stop, setStop] = useState<{ id: string; note: string; status: "stopped" | "active" } | null>(null);
  const [error, setError] = useState("");

  const add = async (e: FormEvent) => {
    e.preventDefault(); setError("");
    try {
      await api(`/api/patients/${patientId}/facts`, { method: "POST", json: { kind, name: form.name, dose: form.dose || null, frequency: form.frequency || null,
        reaction: form.reaction || null, note: form.note || null } });
      setAdding(false); setForm({ name: "", dose: "", frequency: "", reaction: "", note: "" }); onChanged();
    } catch (err) { setError((err as Error).message); }
  };
  const change = async () => {
    if (!stop) return;
    setError("");
    try { await api(`/api/patients/${patientId}/facts/${stop.id}/change`, { method: "POST", json: { status: stop.status, note: stop.note } }); setStop(null); onChanged(); }
    catch (err) { setError((err as Error).message); }
  };

  return (
    <div className="card">
      <div className="row between"><h3 className="tight">{title}</h3>
        {canEdit && !adding && <button className="small" onClick={() => setAdding(true)}>Add {kind}</button>}</div>
      {items.length === 0 && <p className="muted small">None recorded.</p>}
      <ul className="facts">
        {items.map((f) => (
          <li key={f.id} className={f.status}>
            <div className="row between">
              <div>
                <strong>{f.name}</strong>{" "}
                <span className="small">{[f.dose, f.frequency, f.reaction && `reaction: ${f.reaction}`].filter(Boolean).join(", ")}</span>{" "}
                {f.status === "stopped" && <span className="flag neg">stopped</span>}
              </div>
              <div className="row">
                <button className="link small" onClick={() => setOpen(open === f.id ? null : f.id)}>{open === f.id ? "Hide history" : `History (${f.history.length})`}</button>
                {canEdit && <button className="link small" onClick={() => setStop({ id: f.id, note: "", status: f.status === "active" ? "stopped" : "active" })}>
                  {f.status === "active" ? (kind === "medicine" ? "Stop" : "Mark resolved") : "Restart"}</button>}
              </div>
            </div>
            {stop?.id === f.id && (
              <div className="row">
                <input aria-label="Reason" autoFocus value={stop.note} onChange={(e) => setStop({ ...stop, note: e.target.value })} placeholder="Reason (required)" />
                <button className="primary small" disabled={stop.note.trim().length < 3} onClick={change}>Save</button>
                <button className="link small" onClick={() => setStop(null)}>Cancel</button>
              </div>
            )}
            {open === f.id && (
              <ol className="history">
                {f.history.map((h) => (
                  <li key={h.id}>
                    <span className="small muted">{day(h.at)}</span> <span className={`flag ${h.change === "stopped" ? "neg" : h.change === "added" ? "ok" : "hist"}`}>{h.change}</span>{" "}
                    <span className="small">{[h.state.dose, h.state.frequency, h.state.reaction].filter(Boolean).join(", ")}</span>
                    {h.before && h.change === "updated" && <span className="small muted"> (was {[h.before.dose, h.before.frequency].filter(Boolean).join(", ") || "not stated"})</span>}
                    <div className="small">{h.provenance === "encounter" ? <>From an approved report: <Source s={h.source} /></> : <>Clinician entry{h.by ? ` by ${h.by}` : ""}{h.note ? `: ${h.note}` : ""}</>}</div>
                  </li>
                ))}
              </ol>
            )}
          </li>
        ))}
      </ul>
      {adding && (
        <form className="sub" onSubmit={add}>
          <div className="grid2">
            <label>Name<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            {kind === "medicine" ? <>
              <label>Dose<input value={form.dose} onChange={(e) => setForm({ ...form, dose: e.target.value })} placeholder="e.g. 5 mg" /></label>
              <label>Frequency<input value={form.frequency} onChange={(e) => setForm({ ...form, frequency: e.target.value })} placeholder="e.g. once daily" /></label>
            </> : <label>Reaction<input value={form.reaction} onChange={(e) => setForm({ ...form, reaction: e.target.value })} /></label>}
            <label>Source note<input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} placeholder="e.g. from discharge summary" /></label>
          </div>
          <div className="row end"><button type="button" className="link" onClick={() => setAdding(false)}>Cancel</button><button className="primary">Add</button></div>
        </form>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}

function Readings({ p, patientId, canEdit, onChanged }: { p: Profile; patientId: string; canEdit: boolean; onChanged: () => void }) {
  const [code, setCode] = useState("");
  const [adding, setAdding] = useState(false);
  const local = () => { const d = new Date(); d.setSeconds(0, 0); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
  const [form, setForm] = useState({ code: "bp", value: "", value2: "", observed_at: local(), source: "patient_reported", device: "", note: "" });
  const [error, setError] = useState("");
  const [alerted, setAlerted] = useState<{ alert_id: string | null; emergency: Guidance | null } | null>(null);
  const rows: Reading[] = p.readings.filter((r) => !code || r.code === code);
  const codes = [...new Set(p.readings.map((r) => r.code))];

  const add = async (e: FormEvent) => {
    e.preventDefault(); setError(""); setAlerted(null);
    try {
      const res = await api<{ alert_id: string | null; emergency: Guidance | null }>(`/api/patients/${patientId}/readings`, { method: "POST", json: {
        code: form.code, value: Number(form.value), value2: p.codes[form.code].pair ? Number(form.value2) : null,
        observed_at: new Date(form.observed_at).toISOString(), source: form.source, device: form.device || null, note: form.note || null } });
      setAdding(false); setForm({ ...form, value: "", value2: "", device: "", note: "" }); onChanged();
      if (res.emergency) setAlerted(res);
    } catch (err) { setError((err as Error).message); }
  };
  const verify = async (rid: string) => {
    setError("");
    try { await api(`/api/patients/${patientId}/readings/${rid}/verify`, { method: "POST" }); onChanged(); } catch (err) { setError((err as Error).message); }
  };

  return (
    <div className="card">
      <div className="row between">
        <label className="inline">Show<select value={code} onChange={(e) => setCode(e.target.value)}>
          <option value="">All readings</option>{codes.map((c) => <option key={c} value={c}>{p.codes[c].label}</option>)}</select></label>
        {canEdit && !adding && <button className="small" onClick={() => setAdding(true)}>Add reading</button>}
      </div>
      {adding && (
        <form className="sub" onSubmit={add}>
          <div className="grid2">
            <label>Measure<select value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })}>
              {Object.entries(p.codes).map(([k, c]) => <option key={k} value={k}>{c.label} ({c.unit})</option>)}</select></label>
            <label>Source<select value={form.source} onChange={(e) => setForm({ ...form, source: e.target.value })}>
              {Object.entries(p.sources).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label>{p.codes[form.code].pair ? "Systolic" : "Value"} ({p.codes[form.code].unit})<input required type="number" step="any" value={form.value} onChange={(e) => setForm({ ...form, value: e.target.value })} /></label>
            {p.codes[form.code].pair && <label>Diastolic ({p.codes[form.code].unit})<input required type="number" step="any" value={form.value2} onChange={(e) => setForm({ ...form, value2: e.target.value })} /></label>}
            <label>Taken at<input required type="datetime-local" value={form.observed_at} onChange={(e) => setForm({ ...form, observed_at: e.target.value })} /></label>
            {form.source === "device" && <label>Device<input required value={form.device} onChange={(e) => setForm({ ...form, device: e.target.value })} placeholder="e.g. home BP cuff" /></label>}
            <label>Note<input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
          </div>
          <div className="row end"><button type="button" className="link" onClick={() => setAdding(false)}>Cancel</button><button className="primary">Save reading</button></div>
        </form>
      )}
      {alerted?.emergency && <>
        <EmergencyGuidance g={alerted.emergency} forClinician />
        {alerted.alert_id && <p className="small">An urgent alert was raised: <Link to={`/alerts/${alerted.alert_id}`}>open it</Link>.</p>}
      </>}
      <table className="list plain readings">
        <thead><tr><th>Taken</th><th>Measure</th><th>Value</th><th>Source</th><th>From</th><th></th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.id}>
            <td className="small">{when(r.observed_at)}</td>
            <td>{r.label}</td>
            <td><strong>{r.value}</strong> {r.unit}{r.unit_assumed && <> <span className="flag unit" title="The unit was not said aloud; the standard unit is shown">unit not said</span></>}</td>
            <td><span className={`flag ${SOURCE_CLASS[r.verified_by ? "clinician_verified" : r.source]}`}>{r.source_label}</span></td>
            <td>{r.origin ? <Source s={r.origin} /> : <span className="small muted">{[r.device, r.note].filter(Boolean).join(" · ") || (r.entered_by ? `Entered by ${r.entered_by}` : "")}</span>}</td>
            <td>{canEdit && !r.verified_by && <button className="link small" onClick={() => verify(r.id)}>Verify</button>}</td>
          </tr>))}
          {rows.length === 0 && <tr><td colSpan={6} className="muted">No readings.</td></tr>}
        </tbody>
      </table>
      {error && <p className="error">{error}</p>}
    </div>
  );
}
