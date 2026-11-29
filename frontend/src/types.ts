export type Lang = "en" | "hi";
export type CaseType = "FRAUD" | "PAYMENT_ISSUE";

export interface Issue { field: string; problem: string; message: string }
export interface Evidence {
  id: string; source: string; extracted: Record<string, any>; confidence: Record<string, number>;
  issues: Issue[]; confirmed: boolean; confirmed_values: Record<string, any>; has_image: boolean;
}
export interface Complaint {
  id: number; channel: string; text: string; status: "PREPARED" | "APPROVED" | "FILED";
  user_reference: string | null; narrative_source: string; has_pdf: boolean;
}
export interface Deadline { id: number; kind: string; due_at: string; status: string; note: string; source_url: string | null }
export interface Approval { id: number; action: string; status: string; reason: string; approver: string | null }
export interface Msg { role: "user" | "assistant" | "system"; text: string; ts: string }
export interface Hold { reference: string; simulated: boolean; message: string }
export interface CaseView {
  id: string; case_type: CaseType; state: string; language: Lang; created_at: string; data: Record<string, any>;
  allowed_next: string[]; missing: string[]; escalation_triggers: string[]; messages: Msg[]; evidence: Evidence[];
  complaints: Complaint[]; deadlines: Deadline[]; approvals: Approval[]; hold: Hold | null; handoff: Record<string, any> | null;
  audit_chain_ok: boolean; timers: { to_hold: number | null; to_complaints: number | null }; demo_clock_offset_hours: number;
}
export interface ToolEvent { tool: string; args: Record<string, any>; ok: boolean | null; blocked: boolean; state: string }
export interface Reason { key: string; weight: number; hard_block: boolean; en: string; hi: string }
export interface CheckResult {
  band: "green" | "yellow" | "red"; trust_score: number; risk_points: number; hard_blocked: boolean;
  headline_en: string; headline_hi: string; reasons: Reason[]; positives: Reason[]; checked: string[]; not_checked: string[];
  registry: { status: string; reporters: number | null; label?: string; total_reported_inr?: number; window_days: number } | null;
}
export interface AuditEvent { seq: number; type: string; actor: string; ts: string; payload: Record<string, any>; hash: string; prev_hash: string }
export interface Audit { chain_ok: boolean; first_broken_seq: number | null; state_matches_log: boolean; events: AuditEvent[] }
export interface PublicConfig { live: Record<string, boolean>; sandbox_notice: string; demo_clock_offset_hours: number }
