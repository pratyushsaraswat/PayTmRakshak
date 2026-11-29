import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "../api";
import { Badge, Button, Card, ErrorBox } from "../ui";

export default function Admin() {
  const [token, setToken] = useState(localStorage.getItem("rakshak.admin") ?? "");
  const [reviewer, setReviewer] = useState("");
  const [handoffs, setHandoffs] = useState<{ case_id: string; brief: Record<string, any> | null }[]>([]);
  const [approvals, setApprovals] = useState<{ id: number; case_id: string; action: string; reason: string }[]>([]);
  const [stats, setStats] = useState<{ reports: number; vpas: number } | null>(null);
  const [vpa, setVpa] = useState("");
  const [decision, setDecision] = useState("under_review");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setErr(null);
    try {
      const [h, a, s] = await Promise.all([api.admin.handoffs(), api.admin.approvals(), api.admin.registryStats()]);
      setHandoffs(h); setApprovals(a); setStats(s);
    } catch (e) { setErr(errorText(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setErr(null); setMsg(null);
    try { await fn(); setMsg(ok); await load(); } catch (e) { setErr(errorText(e)); }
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

      <Card><p className="mb-1 text-sm font-semibold">Pending approvals ({approvals.length})</p>
        {approvals.map((a) => (
          <div key={a.id} className="mb-2 rounded-lg bg-slate-50 p-2 text-sm"><div>Case <b>{a.case_id}</b>: {a.action}</div><div className="text-xs text-slate-600">{a.reason}</div>
            <div className="mt-1 flex gap-2"><Button kind="ok" disabled={!reviewer.trim()} onClick={() => void act(() => api.admin.decide(a.case_id, a.id, true, reviewer), "Approved")}>Approve</Button>
              <Button kind="danger" disabled={!reviewer.trim()} onClick={() => void act(() => api.admin.decide(a.case_id, a.id, false, reviewer), "Rejected")}>Reject</Button></div></div>))}
        {approvals.length === 0 && <p className="text-xs text-slate-500">Nothing waiting.</p>}</Card>

      <Card><p className="mb-1 text-sm font-semibold">Human hand-off queue ({handoffs.length})</p>
        {handoffs.map((h) => (
          <details key={h.case_id} className="mb-1 rounded-lg bg-slate-50 p-2 text-sm"><summary className="cursor-pointer">Case {h.case_id} <Badge tone="blue">{h.brief?.case_type}</Badge> {h.brief?.victim?.victim_name}</summary>
            <pre className="pre mt-1 max-h-64 overflow-y-auto text-[11px]">{JSON.stringify(h.brief, null, 2)}</pre></details>))}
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
