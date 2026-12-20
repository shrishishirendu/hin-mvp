import type { Measure } from "../api";

const W = 680, H = 190, L = 44, R = 12, T = 12, B = 26;
const SRC: Record<string, string> = { clinician_verified: "#20622a", patient_reported: "#5d6b78", device: "#b07a00", imported: "#a0522d" };

/** A measure over time against the patient's own baseline (MON-02). Hollow red points have a data-quality issue
 * and are left out of the baseline and rules (MON-04); ringed points are the evidence for an open flag. */
export default function TrendChart({ m, evidence }: { m: Measure; evidence: Set<string> }) {
  const pts = m.points;
  if (!pts.length) return null;
  const t = (s: string) => new Date(s).getTime();
  const t0 = Math.min(...pts.map((p) => t(p.at)), m.baseline ? t(m.baseline.start) : Infinity);
  const t1 = Math.max(Date.now(), ...pts.map((p) => t(p.at)));
  const vals = pts.flatMap((p) => [p.value, p.value2 ?? p.value]).concat(m.baseline ? m.parts.flatMap((k) => [m.baseline!.low[k], m.baseline!.high[k]]) : []);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = Math.max(1, (hi - lo) * 0.15); lo -= pad; hi += pad;
  const x = (ms: number) => L + ((ms - t0) / Math.max(1, t1 - t0)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const ticks = [lo + pad, (lo + hi) / 2, hi - pad];
  const days = Math.round((t1 - t0) / 86400000);
  const series = m.parts.map((part) => ({ part, get: (p: (typeof pts)[0]) => (part === "diastolic" ? p.value2! : p.value) }));
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="trend" role="img" aria-label={`${m.label} over ${days} days`}>
      {ticks.map((v) => <g key={v}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className="grid" /><text x={L - 6} y={y(v) + 4} textAnchor="end">{Math.round(v)}</text></g>)}
      {m.baseline && series.map(({ part }) => (
        <g key={part}>
          <rect x={L} width={W - L - R} y={y(m.baseline!.high[part])} height={Math.max(1, y(m.baseline!.low[part]) - y(m.baseline!.high[part]))} className="band" />
          <line x1={L} x2={W - R} y1={y(m.baseline![part])} y2={y(m.baseline![part])} className="median" />
        </g>
      ))}
      {series.map(({ part, get }) => {
        const clean = pts.filter((p) => !p.issues.length);
        return <polyline key={part} className="line" points={clean.map((p) => `${x(t(p.at))},${y(get(p))}`).join(" ")} />;
      })}
      {series.map(({ part, get }) => pts.map((p) => (
        <g key={part + p.id}>
          {evidence.has(p.id) && <circle cx={x(t(p.at))} cy={y(get(p))} r={7.5} className="ring" />}
          <circle cx={x(t(p.at))} cy={y(get(p))} r={3.6} fill={p.issues.length ? "#fff" : SRC[p.source] ?? "#444"}
            stroke={p.issues.length ? "#b42318" : "none"} strokeWidth={1.6}>
            <title>{`${new Date(p.at).toLocaleString()}: ${p.value2 != null ? `${p.value}/${p.value2}` : p.value} ${m.unit} (${p.source_label})${p.issues.length ? ` – ${p.issues.join("; ")}` : ""}`}</title>
          </circle>
        </g>
      )))}
      <text x={L} y={H - 6}>{new Date(t0).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</text>
      <text x={W - R} y={H - 6} textAnchor="end">today</text>
    </svg>
  );
}
