import { useState } from "react";
import { api, errorText } from "../api";
import { dict } from "../i18n";
import type { CaseView, Complaint, Lang } from "../types";
import { Badge, Button, Card, ErrorBox, SandboxNote } from "../ui";

const TITLES: Record<string, string> = {
  bank: "Bank / UPI app complaint", cyber_1930: "1930 script and cybercrime.gov.in field sheet", npci: "NPCI escalation (only if app and bank do not resolve)",
  paytm_ticket: "Paytm payment-issue ticket", victim_summary: "Your summary",
};

function Doc({ c, d, lang, onCase }: { c: CaseView; d: Complaint; lang: Lang; onCase: (c: CaseView) => void }) {
  const t = dict[lang];
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const canFile = d.channel !== "victim_summary";

  async function run(fn: () => Promise<CaseView>) {
    setBusy(true); setErr(null);
    try { onCase(await fn()); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  return (
    <Card>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold">{TITLES[d.channel] ?? d.channel}</span>
        <Badge tone={d.status === "FILED" ? "green" : d.status === "APPROVED" ? "blue" : "slate"}>{d.status === "PREPARED" ? "Prepared, not sent" : d.status}</Badge>
      </div>
      <pre className="pre max-h-56 overflow-y-auto rounded-lg bg-slate-50 p-2 text-xs">{d.text}</pre>
      <p className="mt-1 text-[11px] text-slate-500">
        {d.narrative_source === "llm" ? "Narrative written by AI and checked: every number matches your confirmed facts." : "Narrative built from a fixed template and your own words."}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button kind="ghost" onClick={() => { void navigator.clipboard.writeText(d.text); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? "Copied ✓" : t.copy}</Button>
        {d.has_pdf && <a href={api.pdfUrl(c.id, d.id)} target="_blank" rel="noreferrer" className="rounded-xl px-4 py-2 text-sm font-semibold ring-1 ring-slate-300 hover:bg-slate-50">{t.pdf}</a>}
        {canFile && d.status === "PREPARED" && <Button kind="ok" disabled={busy} onClick={() => void run(() => api.approveComplaint(c.id, d.id))}>{t.approve}</Button>}
      </div>
      {canFile && d.status === "APPROVED" && (
        <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); void run(() => api.filed(c.id, d.id, ref)); }}>
          <input value={ref} onChange={(e) => setRef(e.target.value)} placeholder={t.reference}
            className="flex-1 rounded-lg border border-slate-300 p-2 text-sm" />
          <Button type="submit" disabled={busy || ref.trim().length < 3}>{t.filed}</Button>
        </form>
      )}
      {d.status === "FILED" && <p className="mt-2 text-xs text-emerald-700">Reference you recorded: <b>{d.user_reference}</b></p>}
      <ErrorBox message={err} />
    </Card>
  );
}

export default function Complaints({ c, lang, onCase }: { c: CaseView; lang: Lang; onCase: (c: CaseView) => void }) {
  const t = dict[lang];
  if (c.complaints.length === 0) {
    return (
      <div className="space-y-3 p-3">
        <p className="text-sm text-slate-600">Complaints appear here once your evidence is confirmed and Rakshak has prepared them.</p>
        {c.missing.length > 0 && (
          <Card><p className="text-sm font-semibold">Still needed</p>
            <ul className="mt-1 list-disc pl-5 text-sm text-slate-700">{c.missing.map((m) => <li key={m}>{m}</li>)}</ul></Card>)}
      </div>
    );
  }
  return (
    <div className="space-y-3 p-3">
      {c.case_type === "FRAUD" && (
        <a href="tel:1930" className="block rounded-2xl bg-red-600 p-4 text-center text-lg font-bold text-white shadow hover:bg-red-700">
          📞 {t.call1930}
          <span className="block text-xs font-normal">Reporting within the first hour gives the best chance of stopping the money. Read the script below, then enter the acknowledgement number.</span>
        </a>
      )}
      <SandboxNote>These documents are <b>prepared</b>, not sent. You review, approve and file them yourself. Rakshak cannot file with authorities until Paytm / I4C access is available.</SandboxNote>
      {c.complaints.map((d) => <Doc key={d.id} c={c} d={d} lang={lang} onCase={onCase} />)}
    </div>
  );
}
