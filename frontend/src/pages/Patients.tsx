import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError, dob, patientName, type MatchReview, type PatientBrief, type PatientListItem } from "../api";
import { useAuth } from "../auth";

const EMPTY = { mrn: "", given_name: "", family_name: "", date_of_birth: "", sex: "" };

export default function Patients() {
  const { user } = useAuth();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [items, setItems] = useState<PatientListItem[] | null>(null);
  const [matches, setMatches] = useState<MatchReview[]>([]);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [similar, setSimilar] = useState<{ message: string; candidates: PatientBrief[] } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const t = setTimeout(() => api<PatientListItem[]>(`/api/patients${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`).then(setItems).catch((e) => setError(e.message)), 200);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => { api<MatchReview[]>("/api/patient-matches").then(setMatches).catch(() => setMatches([])); }, []);

  const register = async (e: FormEvent | null, confirm_new = false) => {
    e?.preventDefault();
    setError("");
    try {
      const p = await api<PatientBrief>("/api/patients", { method: "POST", json: { ...form, mrn: form.mrn.trim() || null, sex: form.sex || null, confirm_new } });
      nav(`/patients/${p.id}`);
    } catch (err) {
      const d = err instanceof ApiError ? (err.body as { message?: string; candidates?: PatientBrief[] }) : null;
      if (err instanceof ApiError && err.status === 409 && d?.candidates) setSimilar({ message: d.message ?? "Similar patient found", candidates: d.candidates });
      else setError((err as Error).message);
    }
  };

  return (
    <section>
      <div className="row between">
        <h2>Patients</h2>
        {user?.role === "clinician" && !adding && <button className="primary" onClick={() => setAdding(true)}>Register patient</button>}
      </div>
      <p className="muted small">Synthetic patients only. You see patients from sessions you can open{user?.role === "clinician" ? ", and those you registered" : ""}.</p>

      {matches.length > 0 && (
        <div className="card review">
          <h3 className="tight">Patient matches waiting for a person ({matches.length})</h3>
          <ul className="plain-list">
            {matches.map((m) => (
              <li key={m.session_id}>
                <Link to={`/sessions/${m.session_id}`}>{m.entered?.given_name} {m.entered?.family_name}</Link>
                <span className="small muted"> · {m.interaction_type}, {new Date(m.created_at).toLocaleDateString()} · {m.method}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {adding && (
        <form className="card" onSubmit={(e) => register(e)}>
          <h3 className="tight">Register a patient</h3>
          <div className="grid2">
            <label>Given name<input required value={form.given_name} onChange={(e) => { setForm({ ...form, given_name: e.target.value }); setSimilar(null); }} /></label>
            <label>Family name<input required value={form.family_name} onChange={(e) => { setForm({ ...form, family_name: e.target.value }); setSimilar(null); }} /></label>
            <label>Date of birth<input required type="date" value={form.date_of_birth} onChange={(e) => { setForm({ ...form, date_of_birth: e.target.value }); setSimilar(null); }} /></label>
            <label>MRN (optional; a SYN- number is given if blank)<input value={form.mrn} onChange={(e) => { setForm({ ...form, mrn: e.target.value }); setSimilar(null); }} /></label>
            <label>Sex (optional)<select value={form.sex} onChange={(e) => setForm({ ...form, sex: e.target.value })}>
              <option value="">Not stated</option><option>Female</option><option>Male</option><option>Other</option></select></label>
          </div>
          {similar && (
            <div className="warn">
              <strong>{similar.message}.</strong> Is it one of these?
              <ul className="plain-list">{similar.candidates.map((c) => <li key={c.id}><Link to={`/patients/${c.id}`}>{patientName(c)}</Link> <span className="small">{c.mrn} · born {dob(c.date_of_birth)}</span></li>)}</ul>
              {!similar.message.startsWith("This patient is already") && !similar.message.startsWith("The MRN") &&
                <button type="button" onClick={() => register(null, true)}>No, register a different patient</button>}
            </div>
          )}
          {error && <p className="error">{error}</p>}
          <div className="row end"><button type="button" className="link" onClick={() => { setAdding(false); setForm(EMPTY); setSimilar(null); }}>Cancel</button>
            <button className="primary">Register</button></div>
        </form>
      )}

      <div className="row"><input aria-label="Search patients" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by name or MRN" /></div>
      {error && !adding && <p className="error">{error}</p>}
      {items && items.length === 0 && <p className="muted">No patients yet.</p>}
      {items && items.length > 0 && (
        <table className="list">
          <thead><tr><th>Name</th><th>MRN</th><th>Born</th><th>Encounters</th><th>Last encounter</th></tr></thead>
          <tbody>{items.map((p) => (
            <tr key={p.id} onClick={() => nav(`/patients/${p.id}`)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && nav(`/patients/${p.id}`)}>
              <td>{patientName(p)}</td><td className="mono">{p.mrn}</td><td>{dob(p.date_of_birth)}</td><td>{p.encounters}</td>
              <td>{p.last_encounter ? new Date(p.last_encounter).toLocaleDateString() : "–"}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </section>
  );
}
