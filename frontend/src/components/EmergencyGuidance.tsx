import type { Guidance } from "../api";

/** The fixed emergency guidance (ESC-04). Same text everywhere; never generated. */
export default function EmergencyGuidance({ g, forClinician }: { g: Guidance; forClinician?: boolean }) {
  return (
    <div className="emergency" role="alert">
      {forClinician && <p className="small"><strong>This reading is in the emergency range.</strong> If the patient is not with you, contact them now and give them this guidance.</p>}
      <p className="headline">{g.headline}</p>
      <p className="small">Call 000 straight away for any of these:</p>
      <ul>{g.call_now.map((x) => <li key={x}>{x}</li>)}</ul>
      <p className="small">{g.advice}</p>
      <p className="small muted">{g.not_ai} <span className="mono">Version: {g.version}</span></p>
    </div>
  );
}
