import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api, type Session, type Vocab } from "../api";
import PatientPicker, { type PatientChoice } from "../components/PatientPicker";

type P = { display_name: string; role: string };

export default function NewSession() {
  const nav = useNavigate();
  const [vocab, setVocab] = useState<Vocab | null>(null);
  const [department, setDepartment] = useState("");
  const [type, setType] = useState("");
  const [encounter, setEncounter] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [participants, setParticipants] = useState<P[]>([{ display_name: "", role: "Clinician" }, { display_name: "", role: "Patient" }]);
  const [patient, setPatient] = useState<PatientChoice>({ mode: "existing" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { api<Vocab>("/api/vocab").then(setVocab); }, []);

  const setP = (i: number, patch: Partial<P>) => setParticipants((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (patient.mode === "existing" && !patient.patient) { setError("Choose a patient, enter identifiers, or pick Link later"); return; }
    setBusy(true); setError("");
    try {
      const ids = patient.mode === "new" ? { ...patient.ids, mrn: patient.ids.mrn.trim() || null, sex: patient.ids.sex || null } : null;
      const s = await api<Session>("/api/sessions", { method: "POST", json: {
        department, interaction_type: type, encounter_reference: encounter,
        participants: participants.filter((p) => p.display_name.trim()), reviewer_email: reviewer.trim() || null,
        patient: ids, patient_id: patient.mode === "existing" ? patient.patient?.id : null,
      } });
      nav(`/sessions/${s.id}`);
    } catch (err) { setError((err as Error).message); setBusy(false); }
  };

  if (!vocab) return <p className="muted">Loading…</p>;
  return (
    <form className="card wide" onSubmit={submit}>
      <h2>New recording session</h2>
      <div className="grid2">
        <label>Department<select required value={department} onChange={(e) => setDepartment(e.target.value)}>
          <option value="">Choose…</option>{vocab.departments.map((d) => <option key={d}>{d}</option>)}</select></label>
        <label>Interaction type<select required value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">Choose…</option>{vocab.interaction_types.map((d) => <option key={d}>{d}</option>)}</select></label>
        <label>Encounter reference<input required value={encounter} onChange={(e) => setEncounter(e.target.value)} placeholder="e.g. SYN-0042" /></label>
        <label>Reviewer email (optional)<input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="reviewer@hin.test" /></label>
      </div>
      <h3>Patient</h3>
      <PatientPicker value={patient} onChange={setPatient} />
      <h3>Participants</h3>
      <p className="muted small">At least two. Use synthetic names only.</p>
      {participants.map((p, i) => (
        <div className="row" key={i}>
          <input aria-label="Name" required={i < 2} value={p.display_name} onChange={(e) => setP(i, { display_name: e.target.value })} placeholder="Name" />
          <select aria-label="Role" value={p.role} onChange={(e) => setP(i, { role: e.target.value })}>
            {vocab.participant_roles.map((r) => <option key={r}>{r}</option>)}
          </select>
          {i >= 2 && <button type="button" className="link" onClick={() => setParticipants((ps) => ps.filter((_, j) => j !== i))}>Remove</button>}
        </div>
      ))}
      <button type="button" className="link" onClick={() => setParticipants((ps) => [...ps, { display_name: "", role: "Other" }])}>+ Add participant</button>
      {error && <p className="error">{error}</p>}
      <div className="row end"><button className="primary" disabled={busy}>Create session</button></div>
    </form>
  );
}
