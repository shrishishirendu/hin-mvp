import { useEffect, useState, type FormEvent } from "react";
import { api, type Role, type User } from "../api";

export default function Users() {
  const [users, setUsers] = useState<User[]>([]);
  const [form, setForm] = useState({ email: "", full_name: "", role: "clinician" as Role, password: "" });
  const [error, setError] = useState("");
  const load = () => api<User[]>("/api/users").then(setUsers).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);

  const add = async (e: FormEvent) => {
    e.preventDefault(); setError("");
    try { await api("/api/users", { method: "POST", json: form }); setForm({ ...form, email: "", full_name: "", password: "" }); load(); }
    catch (err) { setError((err as Error).message); }
  };
  const patch = async (u: User, body: Partial<User>) => {
    try { await api(`/api/users/${u.id}`, { method: "PATCH", json: body }); load(); } catch (err) { setError((err as Error).message); }
  };

  return (
    <section>
      <h2>Users</h2>
      <table className="list">
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Active</th></tr></thead>
        <tbody>{users.map((u) => (
          <tr key={u.id}><td>{u.full_name}</td><td>{u.email}</td>
            <td><select value={u.role} onChange={(e) => patch(u, { role: e.target.value as Role })}>
              <option>clinician</option><option>reviewer</option><option>admin</option></select></td>
            <td><input type="checkbox" checked={u.is_active} onChange={(e) => patch(u, { is_active: e.target.checked })} /></td></tr>
        ))}</tbody>
      </table>
      <form className="card" onSubmit={add}>
        <h3>Add user</h3>
        <div className="grid2">
          <label>Full name<input required value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></label>
          <label>Email<input required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
          <label>Role<select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
            <option>clinician</option><option>reviewer</option><option>admin</option></select></label>
          <label>Temporary password (10+ characters)<input required minLength={10} type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        </div>
        {error && <p className="error">{error}</p>}
        <div className="row end"><button className="primary">Add user</button></div>
      </form>
    </section>
  );
}
