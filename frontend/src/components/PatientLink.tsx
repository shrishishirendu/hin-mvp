import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, dob, patientName, type MatchReview } from "../api";
import PatientPicker, { type PatientChoice } from "./PatientPicker";

const FIELD: Record<string, string> = { mrn: "MRN", given_name: "Given name", family_name: "Family name", date_of_birth: "Date of birth" };

/** The session's patient, or the uncertain match a person has to settle (PRF-02). */
export default function PatientLink({ sessionId, canResolve, onChanged }: { sessionId: string; canResolve: boolean; onChanged: () => void }) {
  const [m, setM] = useState<MatchReview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<PatientChoice>({ mode: "existing" });
  const load = useCallback(() => api<MatchReview>(`/api/sessions/${sessionId}/patient-match`).then(setM).catch((e) => setError(e.message)), [sessionId]);
  useEffect(() => { load(); }, [load]);

  const decide = async (decision: "link" | "new", patient_id?: string) => {
    setBusy(true); setError("");
    try { setM(await api<MatchReview>(`/api/sessions/${sessionId}/patient-match`, { method: "POST", json: { decision, patient_id } })); onChanged(); }
    catch (e) { setError((e as Error).message); }
    setBusy(false);
  };

  if (!m) return null;
  if (m.patient) {
    return (
      <div className="card patient-card">
        <div className="row between">
          <div><span className="small muted">Patient</span><h3 className="tight"><Link to={`/patients/${m.patient.id}`}>{patientName(m.patient)}</Link></h3>
            <span className="small muted">{m.patient.mrn} · born {dob(m.patient.date_of_birth)}</span></div>
          <div className="small muted right">{m.status === "resolved" ? `Linked by ${m.decided_by} after review` : m.method}</div>
        </div>
      </div>
    );
  }
  if (m.status !== "needs_review") {
    return (
      <div className="card patient-card">
        <span className="muted small">No patient linked to this session.</span>
        {canResolve && <>
          <PatientPicker value={pick} onChange={(c) => setPick(c.mode === "none" ? { mode: "existing" } : c)} />
          {pick.mode === "existing" && pick.patient && <div className="row end"><button className="primary" disabled={busy} onClick={() => decide("link", pick.patient!.id)}>Link {patientName(pick.patient)}</button></div>}
          {pick.mode === "new" && <p className="small muted">To register a new patient, use the Patients page, then link them here.</p>}
        </>}
        {error && <p className="error">{error}</p>}
      </div>
    );
  }
  return (
    <div className="card patient-card review">
      <h3 className="tight">Patient match needs a person</h3>
      <p className="small">{m.method}. Nothing has been linked; the profile updates once this is settled.</p>
      <table className="list plain match">
        <thead><tr><th></th>{Object.keys(FIELD).map((k) => <th key={k}>{FIELD[k]}</th>)}<th></th></tr></thead>
        <tbody>
          <tr className="entered"><td className="small muted">Entered</td>{Object.keys(FIELD).map((k) => <td key={k}>{k === "date_of_birth" && m.entered?.[k] ? dob(m.entered[k]) : m.entered?.[k] ?? "–"}</td>)}<td></td></tr>
          {m.candidates?.map((c) => (
            <tr key={c.id}>
              <td className="small muted">Existing</td>
              {Object.keys(FIELD).map((k) => <td key={k} className={c.differs.includes(k) ? "differs" : ""}>
                {k === "date_of_birth" ? dob(c.date_of_birth) : (c as unknown as Record<string, string>)[k]}</td>)}
              <td>{canResolve && <button className="small" disabled={busy} onClick={() => decide("link", c.id)}>Same patient</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {canResolve && <div className="row end"><button disabled={busy} onClick={() => decide("new")}>Register as a new patient</button></div>}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
