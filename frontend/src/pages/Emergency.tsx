import { useEffect, useState } from "react";
import { api, type Guidance } from "../api";
import EmergencyGuidance from "../components/EmergencyGuidance";

/** Public page for patients (ESC-04): fixed guidance that points to emergency services. No login, nothing stored. */
export default function Emergency() {
  const [g, setG] = useState<Guidance | null>(null);
  useEffect(() => { api<Guidance>("/api/emergency-guidance").then(setG).catch(() => setG(null)); }, []);
  return (
    <div className="login">
      <div className="card wide">
        <h1>Feeling unwell?</h1>
        {g ? <EmergencyGuidance g={g} /> : <p className="emergency headline">If this is an emergency, call Triple Zero (000) now.</p>}
        <p className="small muted">Synthetic demo of the Healthcare Intelligence Network. <a href="/">Staff sign in</a></p>
      </div>
    </div>
  );
}
