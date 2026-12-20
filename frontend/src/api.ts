export type Role = "clinician" | "reviewer" | "admin";
export type User = { id: string; email: string; full_name: string; role: Role; is_active: boolean };
export type SessionStatus =
  | "awaiting_consent" | "consent_declined" | "ready_to_record" | "recording"
  | "processing" | "ready_for_review" | "approved" | "withdrawn";
export type Participant = {
  id: string; position: number; display_name: string; role: string;
  consent_status: "pending" | "given" | "declined" | "withdrawn"; consent_at: string | null; consent_method: string | null;
};
export type Audio = {
  source: string; filename: string | null; content_type: string; total_chunks: number | null;
  total_bytes: number | null; duration_seconds: number | null; completed_at: string | null;
};
export type Session = {
  id: string; department: string; interaction_type: string; encounter_reference: string; status: SessionStatus;
  created_at: string; participants: Participant[]; audio: Audio | null; reviewer_id: string | null;
  patient: PatientBrief | null; patient_match: null | { status: MatchStatus; method: string; candidate_ids: string[]; decision: string | null; decided_at: string | null };
};
export type SessionListItem = {
  id: string; created_at: string; department: string; interaction_type: string; encounter_reference: string;
  status: SessionStatus; participant_count: number; consent_summary: string; has_audio: boolean;
  patient_name: string | null; patient_match: MatchStatus | null;
};
export type AudioStatus = { audio_id: string; received: number[]; chunk_bytes: number; completed: boolean };
export type Vocab = { departments: string[]; interaction_types: string[]; participant_roles: string[]; consent_methods: string[] };
export type AuditEvent = {
  id: number; at: string; user_email: string | null; role: string | null; action: string;
  object_type: string; object_id: string | null; source_ip: string | null;
};

export const STATUS_LABELS: Record<SessionStatus, string> = {
  awaiting_consent: "Awaiting consent", consent_declined: "Consent declined", ready_to_record: "Ready to record",
  recording: "Recording", processing: "Transcribing", ready_for_review: "Ready for review", approved: "Approved",
  withdrawn: "Consent withdrawn",
};

export type Word = { text: string; start: number; end: number; p: number };
export type Segment = {
  id: string; start: number; end: number; speaker: string; text: string; unclear: boolean; edited: boolean; words: Word[];
};
export type TranscriptVersion = {
  version: number; source: "asr" | "edit"; engine: string | null; glossary_version: string; created_at: string;
  created_by: string | null; note: string | null; segments: Segment[]; flagged_count: number;
};
export type TranscriptState = {
  job: null | { status: "queued" | "running" | "done" | "failed"; error: string | null; engine: string | null;
    audio_seconds: number | null; created_at: string; started_at: string | null; finished_at: string | null };
  low_confidence: number;
  latest_version: number | null;
  versions: { version: number; source: string; created_at: string; created_by: string | null; note: string | null }[];
  transcript: TranscriptVersion | null;
  speakers: Record<string, string>;
};
export type GlossaryEntry = { term: string; type: string; abbreviations: string[]; synonyms: string[]; source: "file" | "admin" };
export type Glossary = { version: string; count: number; types: string[]; entries: GlossaryEntry[] };

export const clock = (sec: number) => {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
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

export type ClinicalItem = {
  id: string; kind: "finding" | "action"; type: string; text: string; source_text: string; segment_id: string;
  value: string | null; unit: string | null; unit_missing: boolean; dose: string | null; frequency: string | null;
  detail: string | null; negated: boolean; uncertain: boolean; historical: boolean; confidence: number;
  in_glossary: boolean | null; review_status: "none" | "open" | "confirmed" | "corrected" | "rejected";
  review_reasons: string[]; corrected_text: string | null; reviewed_by: string | null; reviewed_at: string | null;
  owner: string | null; due: string | null; edited: boolean; confirmed: boolean; confirmed_by: string | null; confirmed_at: string | null;
};
export type ExtractionState = {
  job: null | { id: string; status: "queued" | "running" | "done" | "failed"; error: string | null; engine: string | null;
    transcript_version: number; created_at: string; finished_at: string | null };
  extraction: null | { id: string; engine: string; transcript_version: number; glossary_version: string; finished_at: string;
    dropped: number; stale: boolean };
  latest_transcript_version: number | null;
  findings: ClinicalItem[];
  actions: ClinicalItem[];
  open_review: number;
  suggestion: null | { department: string; interaction_type: string; confidence: number; reason: string; decided: null | "accepted" | "kept" };
  metadata: { department: string; interaction_type: string };
};
export type Focus = { segment_id: string; source_text: string; id: string } | null;

export type ReportBullet = { id: string; text: string; sources: { segment_id: string; start: number }[]; edited: boolean };
export type ReportSection = { key: string; title: string; bullets: ReportBullet[]; none: string };
export type ReportState = {
  header: Record<string, string>;
  open_review: number;
  revisions: { revision: number; status: string; approved_at: string | null; approved_by: string | null; amendment_reason: string | null }[];
  report: null | {
    id: string; revision: number; status: "draft" | "in_review" | "approved" | "superseded"; engine: string; sections: ReportSection[];
    dropped: number; transcript_version: number; generated_at: string; stale: boolean; amendment_reason: string | null;
    submitted_by: string | null; submitted_at: string | null; approved_by: string | null; approved_at: string | null;
    approval: string | null; ai_draft: boolean;
  };
};
export type SearchHit = { kind: "transcript" | "finding" | "action"; segment_id: string; start?: number; snippet: string; match?: string;
  type?: string; text?: string; negated?: boolean };
export type SearchResult = { id: string; created_at: string; department: string; interaction_type: string; encounter_reference: string;
  status: SessionStatus; report_status: string | null; roles: string[]; hits: SearchHit[]; hit_count: number };

/** Download a file from the API with the signed-in user's token. */
export async function download(path: string, fallbackName: string) {
  const res = await fetch(path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) throw new ApiError(res.status, (await res.json().catch(() => ({ detail: res.statusText }))).detail ?? "Download failed");
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type MatchStatus = "linked" | "created" | "selected" | "needs_review" | "resolved";
export type PatientBrief = { id: string; mrn: string; given_name: string; family_name: string; date_of_birth: string; sex: string | null };
export type PatientListItem = PatientBrief & { encounters: number; last_encounter: string | null };
export type PatientIdentifiers = { mrn: string; given_name: string; family_name: string; date_of_birth: string; sex: string };
export type MatchReview = {
  session_id: string; created_at: string; department: string; interaction_type: string; encounter_reference: string;
  patient: PatientBrief | null; status: MatchStatus | null; method?: string; entered?: Record<string, string>;
  candidates?: (PatientBrief & { differs: string[] })[]; decision?: string | null; decided_by?: string | null; decided_at?: string | null;
};
export type SourceRef = { session_id: string; segment_id: string | null; quote: string | null; visible: boolean } | null;
export type FactEvent = { id: string; change: string; state: Record<string, string | null>; before: Record<string, string | null> | null;
  provenance: "encounter" | "clinician_entered"; at: string; by: string | null; note: string | null; source: SourceRef };
export type Fact = { id: string; kind: "medicine" | "allergy"; name: string; dose: string | null; frequency: string | null;
  reaction: string | null; status: "active" | "stopped"; updated_at: string; history: FactEvent[] };
export type Reading = { id: string; code: string; label: string; value: string; unit: string; unit_assumed: boolean; observed_at: string;
  source: "patient_reported" | "device" | "imported" | "clinician_verified"; source_label: string; device: string | null; note: string | null;
  entered_by: string | null; verified_by: string | null; verified_at: string | null; origin: SourceRef };
export type Encounter = { session_id: string; at: string; department: string; interaction_type: string; status: SessionStatus;
  report_status: string | null; visible: boolean; encounter_reference: string | null };
export type PatientProfile = { patient: PatientBrief; encounters: Encounter[]; medicines: Fact[]; allergies: Fact[]; readings: Reading[];
  codes: Record<string, { label: string; unit: string; pair: boolean }>; sources: Record<string, string> };
export type TimelineEntry = { kind: "encounter" | "report" | "medicine" | "allergy" | "reading"; at: string; title: string;
  source: SourceRef; source_label?: string; by?: string | null; note?: string | null; provenance?: string; change?: string;
  device?: string | null; unit_assumed?: boolean; status?: string; report_status?: string | null; session_id?: string };

export const patientName = (p: PatientBrief) => `${p.given_name} ${p.family_name}`;
export const dob = (iso: string) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
export const sourceHref = (s: SourceRef) => s && `/sessions/${s.session_id}${s.segment_id ? `?seg=${s.segment_id}` : ""}`;

export type Point = { id: string; at: string; value: number; value2: number | null; source: string; source_label: string; issues: string[] };
export type PartMap = Record<string, number>;
export type Measure = {
  code: string; label: string; unit: string; parts: string[]; points: Point[];
  baseline: null | (PartMap & { n: number; low: PartMap; high: PartMap; start: string; end: string });
  baseline_note: string | null; recent: null | (PartMap & { n: number }); change?: PartMap; change_pct?: PartMap;
  trend_per_week: PartMap | null; quality: { excluded: number; gap: string | null };
};
export type Deviation = { id: string; code: string; status: "open" | "cleared"; summary: string; evidence_ids: string[];
  baseline: Record<string, unknown> | null; limits: string[]; first_at: string; last_at: string; created_at: string; cleared_at: string | null;
  rule: { id: string; name: string; description: string; status: string } | null };
export type AlertMini = { id: string; status: AlertStatus; urgency: Urgency; assigned_to: string | null; level: number; outcome: string | null;
  title: string; kind: "deviation" | "red_flag"; created_at: string; what_changed: string };
export type MonitoringState = { patient_id: string; measures: Measure[]; deviations: (Deviation & { alert: AlertMini | null })[];
  red_flag_alerts: AlertMini[]; windows: { recent_days: number; baseline_days: number[] } };
export type MonitorRule = { id: string; name: string; code: string; part: string | null; kind: "above" | "below" | "rise" | "fall";
  amount: number; amount_unit: "value" | "percent"; consecutive: number; within_days: number; patient_id: string | null; rationale: string;
  status: "draft" | "approved" | "rejected" | "retired"; description: string; created_by: string; created_at: string;
  decided_by: string | null; decided_at: string | null; decision_note: string | null; retired_at: string | null; urgency: Urgency };
export type ImportRow = { row: number; ok: boolean; error?: string; duplicate?: boolean; measure: string; value_text: string; taken_at: string;
  code?: string; unit_assumed?: boolean };
export type ImportResult = { dry_run: boolean; accepted: number; rejected: number; rows: ImportRow[]; new_flags: number;
  red_flags: number; red_flag_rows: number[]; emergency: Guidance | null };

export type Urgency = "routine" | "urgent";
export type AlertStatus = "open" | "acknowledged" | "closed";
export type Guidance = { version: string; headline: string; call_now: string[]; advice: string; not_ai: string };
export type AlertBrief = { id: string; kind: "deviation" | "red_flag"; urgency: Urgency; title: string; what_changed: string; status: AlertStatus;
  level: number; assigned_to: string | null; assigned_to_id: string | null; ack_due_at: string | null; overdue: boolean; created_at: string;
  first_at: string; last_at: string; flag_cleared: boolean; emergency_guidance: boolean; outcome: string | null;
  patient: { id: string; name: string; mrn: string } | null };
export type AlertDetail = AlertBrief & {
  evidence: { id: string; at: string; value: string; unit: string; source: string; device: string | null }[];
  baseline: Record<string, number> | null; limits: string[]; routing_note: string; escalated_at: string | null;
  acknowledged_by: string | null; acknowledged_at: string | null; outcome_label: string | null; outcome_note: string | null;
  closed_by: string | null; closed_at: string | null; flag_cleared_at: string | null; flag_status: string | null;
  rule: { id: string; name: string; description: string; rationale: string } | null;
  pathway: { id: string; name: string; ack_minutes: number; escalate_to: string } | null;
  guidance: Guidance | null; outcomes: Record<string, string>;
  events: { kind: string; at: string; by: string | null; to: string | null; note: string | null }[]; can_act: boolean };
export type Pathway = { id: string; name: string; urgency: Urgency; first: "treating_clinician" | "user"; first_user: string | null;
  ack_minutes: number; escalate_to: string; rationale: string; status: "draft" | "approved" | "rejected" | "retired"; created_by: string;
  created_at: string; decided_by: string | null; decided_at: string | null; decision_note: string | null; retired_at: string | null };
export type AlertStats = { by_rule: { rule_id: string | null; name: string; alerts: number; closed: number; escalated: number;
  outcomes: Record<string, number>; median_ack_minutes: number | null; false_alarm_rate: number | null }[]; outcomes: Record<string, string> };
export const minutes = (m: number) => (m >= 1440 && m % 1440 === 0 ? `${m / 1440} day${m === 1440 ? "" : "s"}` : m >= 60 && m % 60 === 0 ? `${m / 60} h` : `${m} min`);
