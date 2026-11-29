import { useEffect, useState } from "react";
import { api, errorText } from "../api";
import { dict } from "../i18n";
import type { CaseView, Lang } from "../types";
import { Badge, Button, Card, ErrorBox, SandboxNote, fmtSecs } from "../ui";

const FLOW: Record<string, string[]> = {
  FRAUD: ["REPORTED", "EVIDENCE_VERIFIED", "HOLD_REQUESTED", "COMPLAINTS_PREPARED", "TRACKING", "RESOLVED"],
  PAYMENT_ISSUE: ["REPORTED", "EVIDENCE_VERIFIED", "TAT_CHECKED", "WAITING_REFUND", "COMPLAINTS_PREPARED", "TRACKING", "RESOLVED"],
};
const PLAIN: Record<string, string> = {
  REPORTED: "Story received", EVIDENCE_VERIFIED: "Evidence confirmed", HOLD_REQUESTED: "Hold requested (sandbox)", TAT_CHECKED: "Refund deadline checked",
  WAITING_REFUND: "Waiting for the bank's refund", COMPLAINTS_PREPARED: "Complaints prepared", TRACKING: "Filed, tracking", RESOLVED: "Resolved", ESCALATED: "With a Paytm person",
};
const KIND: Record<string, string> = {
  refund_due: "Refund due", bank_ack_followup: "Bank / app should acknowledge", reversal_due: "Bank should reverse an unauthorised debit",
};

function left(iso: string): string {
  const ms = new Date(iso + "+05:30").getTime() - Date.now();
  if (ms <= 0) return "due now / passed";
  const h = Math.floor(ms / 3.6e6);
  return h >= 24 ? `${Math.floor(h / 24)}d ${h % 24}h left` : `${h}h ${Math.floor((ms % 3.6e6) / 6e4)}m left`;
}

export default function Tracker({ c, lang, onCase }: { c: CaseView; lang: Lang; onCase: (c: CaseView) => void }) {
  const t = dict[lang];
  const [, tick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { const i = setInterval(() => tick((n) => n + 1), 30000); return () => clearInterval(i); }, []);

  const flow = FLOW[c.case_type];
  const idx = flow.indexOf(c.state);
  async function run(fn: () => Promise<CaseView>) {
    setBusy(true); setErr(null);
    try { onCase(await fn()); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  const open = c.state !== "RESOLVED" && c.state !== "ESCALATED";

  return (
    <div className="space-y-3 p-3">
      {c.state === "ESCALATED" && (
        <Card className="bg-sky-50"><p className="text-sm font-semibold">A Paytm support person now has your full case.</p>
          <p className="text-xs text-slate-600">You will not need to explain again. Reason: {c.handoff?.handoff_reason ?? "—"}</p></Card>
      )}
      <Card>
        <ol className="space-y-2">
          {flow.map((s, i) => {
            const done = idx >= 0 && i < idx, now = s === c.state;
            return (
              <li key={s} className="flex items-center gap-2 text-sm">
                <span className={`flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold ${now ? "bg-[#002970] text-white" : done ? "bg-emerald-500 text-white" : "bg-slate-200 text-slate-500"}`}>{done ? "✓" : i + 1}</span>
                <span className={now ? "font-semibold" : done ? "text-slate-700" : "text-slate-400"}>{PLAIN[s]}</span>
              </li>
            );
          })}
        </ol>
      </Card>

      <Card>
        <p className="mb-1 text-sm font-semibold">Speed (measured from your first message)</p>
        <div className="flex gap-4 text-sm"><div><div className="text-xs text-slate-500">Hold requested</div><b>{fmtSecs(c.timers.to_hold)}</b></div>
          <div><div className="text-xs text-slate-500">Complaints ready</div><b>{fmtSecs(c.timers.to_complaints)}</b></div></div>
      </Card>

      {c.hold && (
        <Card><div className="flex items-center gap-2"><span className="text-sm font-semibold">Hold request</span>{c.hold.simulated && <Badge tone="amber">Sandbox</Badge>}</div>
          <p className="mt-1 text-xs text-slate-600">Reference <b>{c.hold.reference}</b>. {c.hold.message}</p></Card>
      )}

      {c.approvals.filter((a) => a.status === "PENDING").map((a) => (
        <SandboxNote key={a.id}>Waiting for a Paytm reviewer to approve <b>{a.action}</b>: {a.reason}.</SandboxNote>
      ))}

      <Card>
        <p className="mb-1 text-sm font-semibold">Deadlines</p>
        {c.deadlines.length === 0 && <p className="text-xs text-slate-500">No deadlines yet.</p>}
        <ul className="space-y-2">
          {c.deadlines.map((d) => (
            <li key={d.id} className="text-sm">
              <div className="flex items-center justify-between"><span>{KIND[d.kind] ?? d.kind}</span>
                <Badge tone={d.status === "MISSED" ? "red" : d.status === "DUE" ? "amber" : d.status === "DONE" ? "green" : "blue"}>{d.status === "PENDING" ? left(d.due_at) : d.status}</Badge></div>
              <p className="text-xs text-slate-500">{d.note}{d.source_url && <> · <a className="underline" href={d.source_url} target="_blank" rel="noreferrer">rule</a></>}</p>
            </li>
          ))}
        </ul>
      </Card>

      {c.escalation_triggers.length > 0 && open && (
        <SandboxNote>A person will review this case because: {c.escalation_triggers.join("; ")}.</SandboxNote>)}
      <ErrorBox message={err} />
      {open && (
        <div className="flex flex-wrap gap-2">
          {c.case_type === "PAYMENT_ISSUE" && c.state !== "REPORTED" && c.state !== "EVIDENCE_VERIFIED" && (
            <Button kind="ok" disabled={busy} onClick={() => void run(() => api.refund(c.id))}>{t.refundArrived}</Button>)}
          {c.case_type === "FRAUD" && (c.state === "COMPLAINTS_PREPARED" || c.state === "TRACKING") && (
            <Button kind="ok" disabled={busy} onClick={() => void run(() => api.markResolved(c.id))}>{t.caseResolved}</Button>)}
          <Button kind="ghost" disabled={busy} onClick={() => void run(() => api.escalate(c.id, "User asked for a person"))}>{t.talkPerson}</Button>
        </div>
      )}
    </div>
  );
}
