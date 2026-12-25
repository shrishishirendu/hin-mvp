import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, STATUS_LABELS, type SessionListItem, type SessionStatus } from "../api";
import { useAuth } from "../auth";

const FILTERS: (SessionStatus | "")[] = ["", "awaiting_consent", "ready_to_record", "recording", "processing", "ready_for_review", "approved", "consent_declined"];

export default function Sessions() {
  const { user } = useAuth();
  const nav = useNavigate();
  const [filter, setFilter] = useState<SessionStatus | "">("");
  const [items, setItems] = useState<SessionListItem[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const q = filter ? `?status_filter=${filter}` : "";
    api<SessionListItem[]>(`/api/sessions${q}`).then(setItems).catch((e) => setError(e.message));
  }, [filter]);

  return (
    <section>
      <div className="row between">
        <h2>My sessions</h2>
        {user?.role === "clinician" && <Link className="button primary" to="/sessions/new">New session</Link>}
      </div>
      <div className="row">
        <label className="inline">Status
          <select value={filter} onChange={(e) => setFilter(e.target.value as SessionStatus | "")}>
            {FILTERS.map((f) => <option key={f} value={f}>{f ? STATUS_LABELS[f] : "All"}</option>)}
          </select>
        </label>
      </div>
      {error && <p className="error">{error}</p>}
      {items && items.length === 0 && <p className="muted">No sessions yet.</p>}
      {items && items.length > 0 && (
        <table className="list">
          <thead><tr><th>Date</th><th>Department</th><th>Type</th><th>Patient</th><th>Encounter</th><th>Consent</th><th>Status</th></tr></thead>
          <tbody>
            {items.map((s) => (
              <tr key={s.id} onClick={() => nav(`/sessions/${s.id}`)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && nav(`/sessions/${s.id}`)}>
                <td>{new Date(s.created_at).toLocaleString()}</td>
                <td>{s.department}</td>
                <td>{s.interaction_type}</td>
                <td>{s.patient_name ?? (s.patient_match === "needs_review" ? <span className="flag rev">Match to review</span> : <span className="muted">–</span>)}</td>
                <td>{s.encounter_reference}</td>
                <td>{s.consent_summary}</td>
                <td><span className={`status s-${s.status}`}>{STATUS_LABELS[s.status]}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
