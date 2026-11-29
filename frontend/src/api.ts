import type { Audit, CaseView, CheckResult, PublicConfig, ToolEvent } from "./types";

const BASE: string = (import.meta.env.VITE_API_URL as string | undefined) ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  detail: any;
  constructor(status: number, detail: any) {
    super(typeof detail === "string" ? detail : detail?.message ?? `Request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

export function reporterId(): string {
  let id = localStorage.getItem("rakshak.reporter");
  if (!id) {
    id = "dev-" + Math.random().toString(36).slice(2, 12);
    localStorage.setItem("rakshak.reporter", id);
  }
  return id;
}

const adminToken = () => localStorage.getItem("rakshak.admin") ?? "";

async function req<T>(path: string, init: RequestInit = {}, admin = false): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> | undefined) };
  if (!(init.body instanceof FormData) && init.body) headers["Content-Type"] = "application/json";
  if (admin && adminToken()) headers["X-Admin-Token"] = adminToken();
  let res: Response;
  try {
    res = await fetch(BASE + path, { ...init, headers });
  } catch {
    throw new ApiError(0, "Cannot reach the Rakshak server. Is the backend running?");
  }
  if (!res.ok) {
    let detail: any = res.statusText;
    try { detail = (await res.json()).detail ?? detail; } catch { /* keep statusText */ }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

const post = <T,>(path: string, body?: unknown, admin = false) =>
  req<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }, admin);

export const api = {
  base: BASE,
  config: () => req<PublicConfig>("/config/public"),
  newCase: (language: string, case_type: string) => post<CaseView>("/cases", { language, case_type, reporter_id: reporterId() }),
  getCase: (id: string) => req<CaseView>(`/cases/${id}`),
  message: (id: string, text: string) => post<{ reply: string; tool_events: ToolEvent[]; case: CaseView }>(`/cases/${id}/messages`, { text }),
  upload: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<{ evidence_id: string; issues: unknown[]; case: CaseView }>(`/cases/${id}/evidence`, { method: "POST", body: fd });
  },
  manual: (id: string, body: Record<string, unknown>) => post<{ case: CaseView }>(`/cases/${id}/evidence/manual`, body),
  transcribe: (blob: Blob, mimeType: string, language?: string) => {
    const fd = new FormData();
    fd.append("file", blob, `clip.${mimeType.includes("ogg") ? "ogg" : "webm"}`);
    if (language) fd.append("language", language);
    return req<{ text: string }>("/transcribe", { method: "POST", body: fd });
  },
  confirm: (id: string, eid: string, values: Record<string, unknown>) => post<CaseView>(`/cases/${id}/evidence/${eid}/confirm`, { values }),
  demoAutorun: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<{ note: string; evidence_id: string; hold: Record<string, any>; complaints: Record<string, any>; case: CaseView }>(
      `/cases/${id}/demo-autorun`, { method: "POST", body: fd });
  },
  approveComplaint: (id: string, cid: number) => post<CaseView>(`/cases/${id}/complaints/${cid}/approve`),
  filed: (id: string, cid: number, reference: string) => post<CaseView>(`/cases/${id}/complaints/${cid}/filed`, { reference }),
  pdfUrl: (id: string, cid: number) => `${BASE}/cases/${id}/complaints/${cid}/pdf`,
  imageUrl: (id: string, eid: string) => `${BASE}/cases/${id}/evidence/${eid}/image`,
  escalate: (id: string, reason: string) => post<CaseView>(`/cases/${id}/escalate`, { reason }),
  refund: (id: string) => post<CaseView>(`/cases/${id}/refund-received`),
  markResolved: (id: string, note?: string) => post<CaseView>(`/cases/${id}/mark-resolved`, { note }),
  audit: (id: string) => req<Audit>(`/cases/${id}/audit`),
  check: (body: { upi_id?: string; message?: string; shop_name?: string; location_hint?: string }) => post<CheckResult>("/check", body),
  demo: {
    seedFraud: () => post<{ note: string; hold: Record<string, any>; complaints: Record<string, any>; case: CaseView }>("/demo/seed-fraud"),
    seedPaymentIssue: () => post<{ note: string; tat: Record<string, any>; complaints: Record<string, any>; case: CaseView }>("/demo/seed-payment-issue"),
    checkExample: () => req<{ message: string }>("/demo/check-example"),
  },
  admin: {
    handoffs: () => req<{ case_id: string; brief: Record<string, any> | null }[]>("/admin/handoffs", {}, true),
    approvals: () => req<{ id: number; case_id: string; action: string; reason: string; args: Record<string, any> }[]>("/admin/approvals", {}, true),
    decide: (case_id: string, id: number, approve: boolean, approver: string) => post<unknown>(`/cases/${case_id}/approvals/${id}/decide`, { approve, approver }, true),
    resolveHandoff: (case_id: string, resolver: string, note?: string) => post<{ ok: boolean; case: CaseView }>(`/admin/handoffs/${case_id}/resolve`, { resolver, note }, true),
    registryStats: () => req<{ reports: number; vpas: number }>("/admin/registry", {}, true),
    allCases: () => req<{ id: string; case_type: string; state: string; language: string; reporter_id: string; created_at: string; victim_name: string | null }[]>("/admin/cases", {}, true),
    review: (vpa: string, reviewer: string, decision: string, note?: string) => post<Record<string, any>>(`/admin/registry/${encodeURIComponent(vpa)}/review`, { reviewer, decision, note }, true),
    advance: (days: number) => post<{ demo_clock_offset_hours: number }>("/admin/clock/advance", { days }, true),
    resetClock: () => post<{ demo_clock_offset_hours: number }>("/admin/clock/reset", undefined, true),
    processDeadlines: () => post<{ changed: unknown[] }>("/admin/process-deadlines", undefined, true),
  },
};

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.detail && typeof e.detail === "object" && Array.isArray(e.detail.issues)) {
      return (e.detail.issues as { field: string; message: string }[]).map((i) => `${i.field}: ${i.message}`).join("; ");
    }
    return e.message;
  }
  return e instanceof Error ? e.message : String(e);
}
