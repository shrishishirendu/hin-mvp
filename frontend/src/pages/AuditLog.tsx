import { useEffect, useState } from "react";
import { api, type AuditEvent } from "../api";

const ACTIONS = ["", "login", "create", "view", "play", "edit", "approve", "export", "delete"];

export default function AuditLog() {
  const [email, setEmail] = useState("");
  const [action, setAction] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [rows, setRows] = useState<AuditEvent[]>([]);
  const [error, setError] = useState("");

  const search = () => {
    const q = new URLSearchParams();
    if (email) q.set("user_email", email);
    if (action) q.set("action", action);
    if (from) q.set("date_from", new Date(from).toISOString());
    if (to) q.set("date_to", new Date(to + "T23:59:59").toISOString());
    api<AuditEvent[]>(`/api/audit?${q}`).then(setRows).catch((e) => setError(e.message));
  };
  useEffect(search, []);

  return (
    <section>
      <h2>Audit log</h2>
      <p className="muted small">Append-only. Every sign-in, create, view, play and edit is recorded.</p>
      <div className="row filters">
        <input placeholder="User email" value={email} onChange={(e) => setEmail(e.target.value)} />
        <select value={action} onChange={(e) => setAction(e.target.value)}>{ACTIONS.map((a) => <option key={a} value={a}>{a || "Any action"}</option>)}</select>
        <label className="inline small">From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="inline small">To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <button className="primary" onClick={search}>Filter</button>
      </div>
      {error && <p className="error">{error}</p>}
      <table className="list">
        <thead><tr><th>When</th><th>User</th><th>Role</th><th>Action</th><th>Object</th><th>IP</th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.id}><td>{new Date(r.at).toLocaleString()}</td><td>{r.user_email}</td><td>{r.role}</td>
            <td><span className="pill">{r.action}</span></td><td className="mono small">{r.object_type} {r.object_id?.slice(0, 8)}</td><td className="mono small">{r.source_ip}</td></tr>
        ))}</tbody>
      </table>
    </section>
  );
}
