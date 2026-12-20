import { useEffect, useState } from "react";
import { api, dob, patientName, type PatientIdentifiers, type PatientListItem } from "../api";

export type PatientChoice = { mode: "none" } | { mode: "existing"; patient?: PatientListItem } | { mode: "new"; ids: PatientIdentifiers };

export const EMPTY_IDS: PatientIdentifiers = { mrn: "", given_name: "", family_name: "", date_of_birth: "", sex: "" };

/** Who the session is about (PRF-02): pick a known patient, or type identifiers and let matching decide. */
export default function PatientPicker({ value, onChange }: { value: PatientChoice; onChange: (c: PatientChoice) => void }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<PatientListItem[]>([]);
  const ids = value.mode === "new" ? value.ids : EMPTY_IDS;

  useEffect(() => {
    const t = setTimeout(() => api<PatientListItem[]>(`/api/patients${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`).then(setFound).catch(() => setFound([])), 200);
    return () => clearTimeout(t);
  }, [q]);

  const setIds = (patch: Partial<PatientIdentifiers>) => onChange({ mode: "new", ids: { ...ids, ...patch } });

  return (
    <div className="patient-picker">
      <div className="tabs">
        <button type="button" className={value.mode === "existing" ? "on" : ""} onClick={() => onChange({ mode: "existing" })}>Find a patient</button>
        <button type="button" className={value.mode === "new" ? "on" : ""} onClick={() => onChange({ mode: "new", ids: EMPTY_IDS })}>Enter identifiers</button>
        <button type="button" className={value.mode === "none" ? "on" : ""} onClick={() => onChange({ mode: "none" })}>Link later</button>
      </div>
      {value.mode === "existing" && (
        <div>
          <input aria-label="Search patients" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or MRN" />
          <ul className="pick-list">
            {found.map((p) => (
              <li key={p.id} className={value.patient?.id === p.id ? "picked" : ""}>
                <button type="button" className="link" onClick={() => onChange({ mode: "existing", patient: p })}>
                  {patientName(p)}</button> <span className="muted small">{p.mrn} · born {dob(p.date_of_birth)} · {p.encounters} encounter{p.encounters === 1 ? "" : "s"}</span>
              </li>
            ))}
            {found.length === 0 && <li className="muted small">No patients you can see match. Enter identifiers instead.</li>}
          </ul>
        </div>
      )}
      {value.mode === "new" && (
        <>
          <div className="grid2">
            <label>Given name<input required value={ids.given_name} onChange={(e) => setIds({ given_name: e.target.value })} /></label>
            <label>Family name<input required value={ids.family_name} onChange={(e) => setIds({ family_name: e.target.value })} /></label>
            <label>Date of birth<input required type="date" value={ids.date_of_birth} onChange={(e) => setIds({ date_of_birth: e.target.value })} /></label>
            <label>MRN (optional)<input value={ids.mrn} onChange={(e) => setIds({ mrn: e.target.value })} placeholder="SYN-…" /></label>
          </div>
          <p className="muted small">If these match one patient exactly the session links to them. A close but uncertain match goes to a person to decide; nothing is linked on a guess.</p>
        </>
      )}
      {value.mode === "none" && <p className="muted small">The session can be linked to a patient later from its page.</p>}
    </div>
  );
}
