export type Role = "clinician" | "reviewer" | "admin";
export type User = { id: string; email: string; full_name: string; role: Role; is_active: boolean };
export type SessionStatus =
  | "awaiting_consent" | "consent_declined" | "ready_to_record" | "recording"
  | "processing" | "ready_for_review" | "approved";
export type Participant = {
  id: string; position: number; display_name: string; role: string;
  consent_status: "pending" | "given" | "declined"; consent_at: string | null; consent_method: string | null;
};
export type Audio = {
  source: string; filename: string | null; content_type: string; total_chunks: number | null;
  total_bytes: number | null; duration_seconds: number | null; completed_at: string | null;
};
export type Session = {
  id: string; department: string; interaction_type: string; encounter_reference: string; status: SessionStatus;
  created_at: string; participants: Participant[]; audio: Audio | null; reviewer_id: string | null;
};
export type SessionListItem = {
  id: string; created_at: string; department: string; interaction_type: string; encounter_reference: string;
  status: SessionStatus; participant_count: number; consent_summary: string; has_audio: boolean;
};
export type AudioStatus = { audio_id: string; received: number[]; chunk_bytes: number; completed: boolean };
export type Vocab = { departments: string[]; interaction_types: string[]; participant_roles: string[]; consent_methods: string[] };
export type AuditEvent = {
  id: number; at: string; user_email: string | null; role: string | null; action: string;
  object_type: string; object_id: string | null; source_ip: string | null;
};

export const STATUS_LABELS: Record<SessionStatus, string> = {
  awaiting_consent: "Awaiting consent", consent_declined: "Consent declined", ready_to_record: "Ready to record",
  recording: "Recording", processing: "Processing", ready_for_review: "Ready for review", approved: "Approved",
};

export class ApiError extends Error {
  constructor(public status: number, message: string, public body?: unknown) { super(message); }
}

let token: string | null = sessionStorage.getItem("hin_token");
let onUnauthorized: () => void = () => {};
export const setToken = (t: string | null) => {
  token = t;
  if (t) sessionStorage.setItem("hin_token", t); else sessionStorage.removeItem("hin_token");
};
export const getToken = () => token;
export const setUnauthorizedHandler = (fn: () => void) => { onUnauthorized = fn; };

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d: { msg?: string }) => d.msg ?? JSON.stringify(d)).join("; ");
  if (detail && typeof detail === "object" && "message" in detail) return String((detail as { message: string }).message);
  return "Request failed";
}

export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let body = init.body;
  if (init.json !== undefined) { headers.set("Content-Type", "application/json"); body = JSON.stringify(init.json); }
  const res = await fetch(path, { ...init, headers, body });
  if (res.status === 401 && token) { setToken(null); onUnauthorized(); }
  if (!res.ok) {
    let parsed: unknown;
    try { parsed = await res.json(); } catch { /* not JSON */ }
    const detail = (parsed as { detail?: unknown })?.detail;
    throw new ApiError(res.status, describe(detail ?? res.statusText), detail);
  }
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? res.json() : res.blob()) as Promise<T>;
}

/** PUT one chunk, retrying with backoff so a dropped connection loses no audio. */
export async function putChunk(sessionId: string, index: number, data: Blob, signal?: AbortSignal): Promise<AudioStatus> {
  let delay = 500;
  for (let attempt = 0; ; attempt++) {
    try {
      return await api<AudioStatus>(`/api/sessions/${sessionId}/audio/chunks/${index}`, {
        method: "PUT", body: data, headers: { "Content-Type": "application/octet-stream" }, signal,
      });
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      if (signal?.aborted || (status >= 400 && status < 500 && status !== 408 && status !== 429)) throw e;
      if (attempt > 30) throw e;
      await new Promise((r) => setTimeout(r, delay));
      delay = Math.min(delay * 2, 10_000);
    }
  }
}
