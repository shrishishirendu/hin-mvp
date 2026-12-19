import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api, type Glossary as G } from "../api";
import { useAuth } from "../auth";

export default function Glossary() {
  const { user } = useAuth();
  const [g, setG] = useState<G | null>(null);
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [form, setForm] = useState({ term: "", type: "medicine", abbreviations: "", synonyms: "" });
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  const load = () => api<G>("/api/glossary").then(setG).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (g?.entries ?? []).filter((e) => (!type || e.type === type) && (!needle ||
      [e.term, ...e.abbreviations, ...e.synonyms].some((x) => x.toLowerCase().includes(needle))));
  }, [g, q, type]);

  const add = async (ev: FormEvent) => {
    ev.preventDefault(); setError(""); setMsg("");
    const split = (v: string) => v.split(",").map((x) => x.trim()).filter(Boolean);
    try {
      const r = await api<{ version: string }>("/api/glossary", { method: "POST", json: {
        term: form.term, type: form.type, abbreviations: split(form.abbreviations), synonyms: split(form.synonyms) } });
      setMsg(`Added ${form.term}. Glossary is now version ${r.version}.`);
      setForm({ ...form, term: "", abbreviations: "", synonyms: "" });
      load();
    } catch (e) { setError((e as Error).message); }
  };

  if (!g) return <p className="muted">{error || "Loading…"}</p>;
  return (
    <section>
      <div className="row between">
        <h2>Medical glossary</h2>
        <span className="pill">version {g.version} · {g.count} entries</span>
      </div>
      <p className="muted small">The speech engine gets these terms as hints, and each transcript records the glossary version it used.
        Starter list for synthetic testing; clinical governance must review it before any real use.</p>
      {user?.role === "admin" && (
        <form className="card" onSubmit={add}>
          <h3>Add an entry</h3>
          <div className="row">
            <input placeholder="Term" value={form.term} onChange={(e) => setForm({ ...form, term: e.target.value })} required />
            <select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>{g.types.map((t) => <option key={t}>{t}</option>)}</select>
            <input placeholder="Abbreviations, comma separated" value={form.abbreviations} onChange={(e) => setForm({ ...form, abbreviations: e.target.value })} />
            <input placeholder="Synonyms or brand names" value={form.synonyms} onChange={(e) => setForm({ ...form, synonyms: e.target.value })} />
            <button className="primary">Add</button>
          </div>
          {msg && <p className="small">{msg}</p>}
        </form>
      )}
      <div className="row filters">
        <input placeholder="Search terms, abbreviations, brands" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={type} onChange={(e) => setType(e.target.value)}><option value="">All types</option>{g.types.map((t) => <option key={t}>{t}</option>)}</select>
        <span className="small muted">{shown.length} shown</span>
      </div>
      {error && <p className="error">{error}</p>}
      <table className="list">
        <thead><tr><th>Term</th><th>Type</th><th>Abbreviations</th><th>Synonyms and brands</th><th>Source</th></tr></thead>
        <tbody>
          {shown.slice(0, 300).map((e) => (
            <tr key={e.term}><td>{e.term}</td><td className="muted">{e.type}</td><td className="mono">{e.abbreviations.join(", ")}</td>
              <td className="small">{e.synonyms.join(", ")}</td><td className="small muted">{e.source === "admin" ? "added by admin" : "starter list"}</td></tr>
          ))}
        </tbody>
      </table>
      {shown.length > 300 && <p className="small muted">Showing the first 300. Search to narrow it down.</p>}
    </section>
  );
}
