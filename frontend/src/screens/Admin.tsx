import { useCallback, useEffect, useState } from "react";
import { api, ApiError, errorText } from "../api";
import type { CaseView } from "../types";
import { Badge, Button, Card, ErrorBox } from "../ui";

export default function Admin({ onOpenCase }: { onOpenCase: (c: CaseView) => void }) {
  const [token, setToken] = useState(localStorage.getItem("rakshak.admin") ?? "");
  const [reviewer, setReviewer] = useState("");
  const [handoffs, setHandoffs] = useState<{ case_id: string; brief: Record<string, any> | null }[]>([]);
  const [approvals, setApprovals] = useState<{ id: number; case_id: string; action: string; reason: string }[]>([]);
  const [stats, setStats] = useState<{ reports: number; vpas: number } | null>(null);
  const [vpa, setVpa] = useState("");
  const [decision, setDecision] = useState("under_review");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [autorunBusy, setAutorunBusy] = useState(false);
  const [autorunNote, setAutorunNote] = useState<string | null>(null);
  const [cases, setCases] = useState<{ id: string; case_type: string; state: string; reporter_id: string; created_at: string; victim_name: string | null }[]>([]);

  const load = useCallback(async () => {
    setErr(null);
    try {
      const [h, a, s, allCases] = await Promise.all([api.admin.handoffs(), api.admin.approvals(), api.admin.registryStats(), api.admin.allCases()]);
      setHandoffs(h); setApprovals(a); setStats(s); setCases(allCases);
    } catch (e) { setErr(errorText(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setErr(null); setMsg(null);
    try { await fn(); setMsg(ok); await load(); } catch (e) { setErr(errorText(e)); }
  }

  async function runAutopilot(file: File) {
    setErr(null); setAutorunNote(null); setAutorunBusy(true);
    try {
      const fresh = await api.newCase("en", "FRAUD");
      try {
        const r = await api.demoAutorun(fresh.id, file);
        setAutorunNote(r.note);
        localStorage.setItem("rakshak.case", r.case.id);
        onOpenCase(r.case);
      } catch (e) {
        setErr(errorText(e));
        // Even on a failed auto-confirm, open the case so the screenshot/extraction already done
        // can be finished by hand in the Evidence tab instead of being thrown away.
        if (e instanceof ApiError && e.detail?.case) { localStorage.setItem("rakshak.case", e.detail.case.id); onOpenCase(e.detail.case); }
      }
    } catch (e) { setErr(errorText(e)); } finally { setAutorunBusy(false); }
  }
  return (
    <div className="space-y-3 p-3">
      <Card className="space-y-2">
        <p className="text-sm font-semibold">Paytm reviewer console (prototype)</p>
        <input value={token} onChange={(e) => { setToken(e.target.value); localStorage.setItem("rakshak.admin", e.target.value); }} placeholder="Admin token (if the server sets ADMIN_TOKEN)"
          className="w-full rounded-lg border border-slate-300 p-2 text-sm" />
        <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name (required for approvals and reviews)" className="w-full rounded-lg border border-slate-300 p-2 text-sm" />
        <Button kind="ghost" onClick={() => void load()}>Refresh</Button>
      </Card>
      <ErrorBox message={err} />
      {msg && <p className="rounded-xl bg-emerald-50 p-2 text-sm text-emerald-800">{msg}</p>}

      <Card className="space-y-2">
        <p className="text-sm font-semibold">Demo autopilot (judges demo only)</p>
        <p className="text-xs text-slate-600">
          Starts a new FRAUD case, reads the screenshot with real AI, then auto-fills demo victim details, auto-confirms the
          extraction, requests the hold and prepares all complaints — no further taps. <b>This skips the real product's human
          confirmation step</b>; say so out loud when demoing it.
        </p>
        <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" disabled={autorunBusy}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) void runAutopilot(f); e.target.value = ""; }}
          className="w-full rounded-lg border border-slate-300 p-2 text-sm" />
        {autorunBusy && <p className="text-xs text-slate-500">Running…</p>}
        {autorunNote && <p className="rounded-lg bg-amber-50 p-2 text-xs text-amber-900">{autorunNote}</p>}
      </Card>

      <Card><p className="mb-1 text-sm font-semibold">All cases ({cases.length})</p>
        <div className="max-h-80 space-y-1 overflow-y-auto">
          {cases.map((cs) => (
            <div key={cs.id} className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 p-2 text-xs">
              <div>
                <div><b>{cs.id}</b> <Badge tone="blue">{cs.case_type}</Badge> <Badge>{cs.state}</Badge></div>
                <div className="text-slate-500">{cs.victim_name ?? "(no name yet)"} · {cs.reporter_id} · {cs.created_at}</div>
              </div>
              <Button kind="ghost" onClick={() => { localStorage.setItem("rakshak.case", cs.id); api.getCase(cs.id).then(onOpenCase).catch((e) => setErr(errorText(e))); }}>Open</Button>
            </div>))}
        </div>
        {cases.length === 0 && <p className="text-xs text-slate-500">No cases yet.</p>}</Card>

      <Card><p className="mb-1 text-sm font-semibold">Pending approvals ({approvals.length})</p>
        {approvals.map((a) => (
          <div key={a.id} className="mb-2 rounded-lg bg-slate-50 p-2 text-sm"><div>Case <b>{a.case_id}</b>: {a.action}</div><div className="text-xs text-slate-600">{a.reason}</div>
            <div className="mt-1 flex gap-2"><Button kind="ok" disabled={!reviewer.trim()} onClick={() => void act(() => api.admin.decide(a.case_id, a.id, true, reviewer), "Approved")}>Approve</Button>
              <Button kind="danger" disabled={!reviewer.trim()} onClick={() => void act(() => api.admin.decide(a.case_id, a.id, false, reviewer), "Rejected")}>Reject</Button></div></div>))}
        {approvals.length === 0 && <p className="text-xs text-slate-500">Nothing waiting.</p>}</Card>

      <Card><p className="mb-1 text-sm font-semibold">Human hand-off queue ({handoffs.length})</p>
        {handoffs.map((h) => (
          <div key={h.case_id} className="mb-2 rounded-lg bg-slate-50 p-2 text-sm">
            <details><summary className="cursor-pointer">Case {h.case_id} <Badge tone="blue">{h.brief?.case_type}</Badge> {h.brief?.victim?.victim_name}</summary>
              <pre className="pre mt-1 max-h-64 overflow-y-auto text-[11px]">{JSON.stringify(h.brief, null, 2)}</pre></details>
            <div className="mt-1">
              <Button kind="ok" disabled={!reviewer.trim()} onClick={() => void act(() => api.admin.resolveHandoff(h.case_id, reviewer), "Case resolved")}>Mark resolved</Button>
            </div>
          </div>))}
        {handoffs.length === 0 && <p className="text-xs text-slate-500">No cases handed over yet.</p>}</Card>

      <Card className="space-y-2"><p className="text-sm font-semibold">Warning registry {stats && <span className="font-normal text-slate-500">({stats.reports} verified reports, {stats.vpas} UPI IDs)</span>}</p>
        <input value={vpa} onChange={(e) => setVpa(e.target.value)} placeholder="UPI ID to review" className="w-full rounded-lg border border-slate-300 p-2 text-sm" />
        <select value={decision} onChange={(e) => setDecision(e.target.value)} className="w-full rounded-lg border border-slate-300 p-2 text-sm">
          <option value="under_review">Mark under review</option><option value="confirmed">Confirm as fraud (needs evidence)</option><option value="dismissed">Dismiss (reset)</option></select>
        <Button disabled={!vpa.trim() || !reviewer.trim()} onClick={() => void act(() => api.admin.review(vpa, reviewer, decision), "Registry updated")}>Apply</Button></Card>

      <Card className="space-y-2"><p className="text-sm font-semibold">Demo clock (for showing deadlines passing; the app shows a badge while it is on)</p>
        <div className="flex flex-wrap gap-2">
          <Button kind="ghost" onClick={() => void act(() => api.admin.advance(1), "+1 day")}>+1 day</Button>
          <Button kind="ghost" onClick={() => void act(() => api.admin.advance(10), "+10 days")}>+10 days</Button>
          <Button kind="ghost" onClick={() => void act(() => api.admin.resetClock(), "Clock reset")}>Reset</Button>
          <Button onClick={() => void act(() => api.admin.processDeadlines(), "Deadlines processed")}>Process deadlines now</Button></div></Card>
    </div>
  );
}
