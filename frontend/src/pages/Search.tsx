import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, clock, STATUS_LABELS, type SearchResult, type Vocab } from "../api";

type Filters = { q: string; date_from: string; date_to: string; department: string; interaction_type: string; role: string };
const EMPTY: Filters = { q: "", date_from: "", date_to: "", department: "", interaction_type: "", role: "" };

function Highlight({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>;
  const rx = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "ig");
  return <>{text.split(rx).map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}</>;
}

export default function Search() {
  const [vocab, setVocab] = useState<Vocab | null>(null);
  const [f, setF] = useState<Filters>(EMPTY);
  const [res, setRes] = useState<{ terms: string[]; results: SearchResult[] } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<Vocab>("/api/vocab").then(setVocab); }, []);

  const run = async (e?: React.FormEvent) => {
    e?.preventDefault(); setError("");
    const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
    try { setRes(await api(`/api/search?${qs}`)); } catch (err) { setError((err as Error).message); }
  };
  const set = (k: keyof Filters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <section>
      <h2>Search</h2>
      <form className="card search-form" onSubmit={run}>
        <label className="grow">Medical term or words said<input value={f.q} onChange={set("q")} placeholder="e.g. CRP, amlodipine, chest pain" autoFocus /></label>
        <label>From<input type="date" value={f.date_from} onChange={set("date_from")} /></label>
        <label>To<input type="date" value={f.date_to} onChange={set("date_to")} /></label>
        <label>Department<select value={f.department} onChange={set("department")}><option value="">Any</option>
          {vocab?.departments.map((d) => <option key={d}>{d}</option>)}</select></label>
        <label>Interaction<select value={f.interaction_type} onChange={set("interaction_type")}><option value="">Any</option>
          {vocab?.interaction_types.map((d) => <option key={d}>{d}</option>)}</select></label>
        <label>Participant role<select value={f.role} onChange={set("role")}><option value="">Any</option>
          {vocab?.participant_roles.map((d) => <option key={d}>{d}</option>)}</select></label>
        <div className="row"><button className="primary">Search</button>
          <button type="button" className="link" onClick={() => { setF(EMPTY); setRes(null); }}>Clear</button></div>
      </form>
      {error && <p className="error">{error}</p>}
      {res && <>
        <p className="small muted">{res.results.length} session(s){res.terms.length > 1 ? ` · also matched: ${res.terms.filter((t) => t !== f.q.trim().toLowerCase()).join(", ")}` : ""}. Only sessions you can open are searched.</p>
        <ul className="results">
          {res.results.map((r) => (
            <li key={r.id} className="card">
              <div className="row between">
                <Link to={`/sessions/${r.id}`}><strong>{r.interaction_type}</strong> · {r.department} · {r.encounter_reference}</Link>
                <span className="small muted">{new Date(r.created_at).toLocaleDateString()} · {STATUS_LABELS[r.status]}{r.report_status ? ` · report ${r.report_status.replace("_", " ")}` : ""}</span>
              </div>
              {r.hits.length > 0 && <ul className="hits">
                {r.hits.map((h, i) => (
                  <li key={i}>
                    <Link to={`/sessions/${r.id}?seg=${h.segment_id}`} className="small">
                      {h.kind === "transcript" ? <>▶ {clock(h.start ?? 0)} said: “<Highlight text={h.snippet} terms={res.terms} />”</>
                        : <><span className="flag hist">{h.kind === "action" ? "action" : h.type}</span> {h.text}{h.negated ? " (absent)" : ""} · said: “<Highlight text={h.snippet} terms={res.terms} />”</>}
                    </Link>
                  </li>
                ))}
                {r.hit_count > r.hits.length && <li className="small muted">and {r.hit_count - r.hits.length} more</li>}
              </ul>}
            </li>
          ))}
        </ul>
      </>}
    </section>
  );
}
