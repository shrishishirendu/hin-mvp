import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type AlertBrief } from "../api";
import { useAuth } from "../auth";

const ago = (iso: string) => {
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  return m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};
const due = (iso: string) => {
  const m = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
  return m <= 0 ? "overdue" : m < 60 ? `${m} min` : m < 1440 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} d`;
};

/** The alert inbox (ESC-01..03): urgent and overdue first. */
export default function Alerts() {
  const { user } = useAuth();
  const [tab, setTab] = useState<"mine" | "all" | "closed">("mine");
  const [rows, setRows] = useState<AlertBrief[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    const q = tab === "closed" ? "scope=all&state=closed" : `scope=${tab}&state=active`;
    api<AlertBrief[]>(`/api/alerts?${q}`).then(setRows).catch((e) => setError(e.message));
  }, [tab]);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);

  return (
    <section>
      <h2>Alerts</h2>
      <p className="muted small">Alerts come from rules a reviewer approved, and from readings in the emergency range. They reach people by an approved pathway and escalate if nobody acknowledges them in time. An alert closes only when someone records what was done.</p>
      <div className="tabs">
        <button className={tab === "mine" ? "on" : ""} onClick={() => setTab("mine")}>{user?.role === "reviewer" ? "For me and unrouted" : "For me"}</button>
        <button className={tab === "all" ? "on" : ""} onClick={() => setTab("all")}>All I can see</button>
        <button className={tab === "closed" ? "on" : ""} onClick={() => setTab("closed")}>Closed</button>
      </div>
      {error && <p className="error">{error}</p>}
      {rows && rows.length === 0 && <p className="muted">No alerts here.</p>}
      {rows && rows.length > 0 && (
        <table className="list">
          <thead><tr><th></th><th>Alert</th><th>Patient</th><th>With</th><th>Acknowledge within</th><th>Raised</th></tr></thead>
          <tbody>{rows.map((a) => (
            <tr key={a.id} className={a.urgency === "urgent" && a.status === "open" ? "urgent-row" : ""}>
              <td><span className={`flag ${a.urgency === "urgent" ? "neg" : "hist"}`}>{a.urgency}</span></td>
              <td><Link to={`/alerts/${a.id}`}><strong>{a.title}</strong></Link><div className="small muted">{a.what_changed}</div>
                {a.flag_cleared && a.status !== "closed" && <div className="small">Readings have since settled</div>}</td>
              <td>{a.patient ? <Link to={`/patients/${a.patient.id}`}>{a.patient.name}</Link> : "–"}<div className="small muted">{a.patient?.mrn}</div></td>
              <td>{a.assigned_to ?? <span className="flag rev">unrouted</span>}{a.level === 2 && <div className="small chg">escalated</div>}</td>
              <td>{a.status === "open" ? (a.ack_due_at ? <span className={a.overdue ? "chg" : ""}>{due(a.ack_due_at)}</span> : "–")
                : <span className={`flag ${a.status === "closed" ? "ok" : "rev"}`}>{a.status}</span>}</td>
              <td className="small">{ago(a.created_at)}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </section>
  );
}
