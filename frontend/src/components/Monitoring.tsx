import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type ImportResult, type MonitoringState } from "../api";
import EmergencyGuidance from "./EmergencyGuidance";
import TrendChart from "./TrendChart";

const when = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const sign = (n: number) => (n > 0 ? `+${n}` : `${n}`);

/** Readings against the patient's own baseline, data-quality notes, possible deviations and import (MON-01..04). */
export default function Monitoring({ patientId, canEdit, onChanged }: { patientId: string; canEdit: boolean; onChanged: () => void }) {
  const [m, setM] = useState<MonitoringState | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api<MonitoringState>(`/api/patients/${patientId}/monitoring`).then(setM).catch((e) => setError(e.message)), [patientId]);
  useEffect(() => { load(); }, [load]);
  if (!m) return error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>;
  const open = m.deviations.filter((d) => d.status === "open");
  const evidence = new Set(open.flatMap((d) => d.evidence_ids));

  const red = m.red_flag_alerts.filter((a) => a.status !== "closed");
  return (
    <div className="monitoring">
      {red.map((a) => (
        <div key={a.id} className="card deviation">
          <div className="row between"><strong><span className="flag neg">urgent</span> {a.title}</strong><span className="small muted">{new Date(a.created_at).toLocaleString()}</span></div>
          <p>{a.what_changed}</p>
          <p className="small">Alert <Link to={`/alerts/${a.id}`}>{a.status}</Link>{a.assigned_to ? `, with ${a.assigned_to}` : ", waiting in the reviewers' queue"}{a.level === 2 ? " (escalated)" : ""}.</p>
        </div>
      ))}
      {open.map((d) => (
        <div key={d.id} className="card deviation">
          <div className="row between"><strong>Possible deviation: {d.rule?.name}</strong><span className="small muted">raised {new Date(d.created_at).toLocaleString()}</span></div>
          <p>{d.summary}</p>
          <p className="small">Readings from {when(d.first_at)} to {when(d.last_at)} are ringed on the chart. Rule: {d.rule?.description}.</p>
          <ul className="small limits">{d.limits.map((l) => <li key={l}>{l}</li>)}</ul>
          {d.alert && <p className="small">Alert <Link to={`/alerts/${d.alert.id}`}>{d.alert.status}</Link>{d.alert.assigned_to ? `, with ${d.alert.assigned_to}` : ", waiting in the reviewers' queue"}{d.alert.level === 2 ? " (escalated)" : ""}.</p>}
          <p className="small muted">This is a prompt to look, not a diagnosis.</p>
        </div>
      ))}
      {m.measures.map((x) => (
        <div key={x.code} className="card measure">
          <div className="row between">
            <h3 className="tight">{x.label} <span className="small muted">{x.unit}</span></h3>
            <span className="small muted">{x.points.length} reading{x.points.length === 1 ? "" : "s"}</span>
          </div>
          {x.points.length >= 3 ? <TrendChart m={x} evidence={evidence} /> : <p className="small muted">{x.points.map((pt) => `${new Date(pt.at).toLocaleDateString()}: ${pt.value2 != null ? `${pt.value}/${pt.value2}` : pt.value} ${x.unit} (${pt.source_label})`).join(" · ")}</p>}
          <div className="stats">
            {x.parts.map((p) => (
              <div key={p}>
                {x.parts.length > 1 && <div className="small muted cap">{p}</div>}
                <div><span className="small muted">Baseline</span> {x.baseline ? <strong>{x.baseline[p]}</strong> : "–"}
                  {x.baseline && <span className="small muted"> ({x.baseline.low[p]}–{x.baseline.high[p]})</span>}</div>
                <div><span className="small muted">Last {m.windows.recent_days} days</span> {x.recent ? <strong>{x.recent[p]}</strong> : "–"}
                  {x.change && <span className={`small ${Math.abs(x.change[p]) >= 5 ? "chg" : "muted"}`}> {sign(x.change[p])} vs baseline</span>}</div>
                <div><span className="small muted">Trend</span> {x.trend_per_week ? `${sign(x.trend_per_week[p])} per week` : "–"}</div>
              </div>
            ))}
          </div>
          <p className="small muted">
            {x.baseline ? `Baseline: median of ${x.baseline.n} readings from ${when(x.baseline.start)} to ${when(x.baseline.end)}.` : `${x.baseline_note}.`}
            {x.recent ? ` Recent: ${x.recent.n} reading${x.recent.n === 1 ? "" : "s"}.` : ""}
          </p>
          {(x.quality.excluded > 0 || x.quality.gap) && (
            <p className="small quality">
              {x.quality.excluded > 0 && <>{x.quality.excluded} reading{x.quality.excluded === 1 ? "" : "s"} with a data issue (hollow red) left out of the baseline and rules. </>}
              {x.quality.gap}
            </p>
          )}
        </div>
      ))}
      {m.measures.length === 0 && <p className="muted">No readings yet.</p>}
      {m.deviations.some((d) => d.status === "cleared") && (
        <div className="card">
          <h3 className="tight">Earlier flags</h3>
          <ul className="plain-list small">{m.deviations.filter((d) => d.status === "cleared").map((d) => (
            <li key={d.id}>{when(d.created_at)}: {d.rule?.name}, cleared {d.cleared_at ? when(d.cleared_at) : ""}{d.limits.includes("Cleared because its rule was retired") ? " (rule retired)" : " (later readings no longer met the rule)"}</li>))}
          </ul>
        </div>
      )}
      <p className="small muted">Flags come only from <Link to="/rules">rules</Link> a clinician wrote and a reviewer approved.</p>
      {canEdit && <Importer patientId={patientId} onDone={() => { load(); onChanged(); }} />}
    </div>
  );
}

function Importer({ patientId, onDone }: { patientId: string; onDone: () => void }) {
  const [content, setContent] = useState("");
  const [name, setName] = useState("");
  const [source, setSource] = useState<"device" | "imported" | "patient_reported">("device");
  const [device, setDevice] = useState("");
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [done, setDone] = useState<ImportResult | null>(null);
  const [error, setError] = useState("");

  const send = async (dry_run: boolean) => {
    setError("");
    try {
      const r = await api<ImportResult>(`/api/patients/${patientId}/readings/import`, { method: "POST", json: { content, source, device: device || null, dry_run } });
      if (dry_run) setPreview(r); else { setDone(r); setPreview(null); setContent(""); setName(""); onDone(); }
    } catch (e) { setError((e as Error).message); }
  };

  return (
    <div className="card">
      <h3 className="tight">Import readings from a file</h3>
      <p className="small muted">A CSV export with the columns measure, value, taken_at and unit (for example: Blood pressure, 148/92, 2026-12-01 07:30, mmHg). Rows are checked first; nothing is saved until you confirm.</p>
      <div className="grid2">
        <label>File<input type="file" accept=".csv,text/csv" onChange={async (e) => {
          const f = e.target.files?.[0]; setPreview(null); setDone(null);
          if (f) { setName(f.name); setContent(await f.text()); }
        }} /></label>
        <label>Source<select value={source} onChange={(e) => setSource(e.target.value as typeof source)}>
          <option value="device">Device</option><option value="imported">Imported (another system)</option><option value="patient_reported">Patient-reported</option></select></label>
        {source === "device" && <label>Device<input value={device} onChange={(e) => setDevice(e.target.value)} placeholder="e.g. Home BP cuff" /></label>}
      </div>
      <div className="row end"><button disabled={!content} onClick={() => send(true)}>Check {name || "file"}</button></div>
      {preview && (
        <>
          <p><strong>{preview.accepted}</strong> row{preview.accepted === 1 ? "" : "s"} can be added, <strong>{preview.rejected}</strong> will not.</p>
          {preview.rows.some((r) => !r.ok) && (
            <table className="list plain small">
              <thead><tr><th>Row</th><th>Measure</th><th>Value</th><th>Taken</th><th>Why not</th></tr></thead>
              <tbody>{preview.rows.filter((r) => !r.ok).map((r) => <tr key={r.row}><td>{r.row}</td><td>{r.measure}</td><td>{r.value_text}</td><td>{r.taken_at}</td><td>{r.error}</td></tr>)}</tbody>
            </table>
          )}
          {preview.red_flag_rows.length > 0 && <p className="small quality">Row{preview.red_flag_rows.length === 1 ? "" : "s"} {preview.red_flag_rows.join(", ")} {preview.red_flag_rows.length === 1 ? "is" : "are"} in the emergency range and will raise an urgent alert.</p>}
          {preview.rows.some((r) => r.ok && r.unit_assumed) && <p className="small quality">Some rows have no unit; they are added with the standard unit and marked.</p>}
          <div className="row end"><button className="primary" disabled={!preview.accepted} onClick={() => send(false)}>Add {preview.accepted} reading{preview.accepted === 1 ? "" : "s"}</button></div>
        </>
      )}
      {done && <p className="small">Added {done.accepted} reading{done.accepted === 1 ? "" : "s"}.{done.new_flags ? ` ${done.new_flags} new possible deviation${done.new_flags === 1 ? "" : "s"}.` : ""}{done.red_flags ? ` ${done.red_flags} urgent alert${done.red_flags === 1 ? "" : "s"} raised.` : ""}</p>}
      {done?.emergency && <EmergencyGuidance g={done.emergency} forClinician />}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
