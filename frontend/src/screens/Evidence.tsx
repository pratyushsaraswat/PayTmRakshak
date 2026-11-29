import { useState } from "react";
import { api, errorText } from "../api";
import { dict } from "../i18n";
import type { CaseView, Evidence as Ev, Lang } from "../types";
import { Badge, Button, Card, ErrorBox } from "../ui";

const FIELDS: { key: string; label: string; type?: string }[] = [
  { key: "amount_inr", label: "Amount (₹)", type: "number" },
  { key: "utr", label: "UTR / reference (12 digits)" },
  { key: "payee_vpa", label: "Paid to UPI ID" },
  { key: "timestamp_iso", label: "Date & time (YYYY-MM-DDTHH:MM)", type: "text" },
];
const STATUSES = ["success", "failed", "pending", "unknown"];

function ValuesForm({ initial, ev, busy, onSubmit, cta }: {
  initial: Record<string, any>; ev?: Ev; busy: boolean; cta: string; onSubmit: (v: Record<string, any>) => void;
}) {
  const [v, setV] = useState<Record<string, any>>({ status: "unknown", ...initial });
  const problem = (f: string) => ev?.issues.filter((i) => i.field === f && i.problem !== "unknown_handle") ?? [];
  return (
    <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); onSubmit(v); }}>
      {FIELDS.map((f) => (
        <label key={f.key} className="block text-xs font-medium text-slate-600">
          <span className="flex items-center gap-2">{f.label}
            {ev && ev.confidence[f.key] !== undefined && (
              <Badge tone={ev.confidence[f.key] >= 0.85 ? "green" : "amber"}>read {Math.round(ev.confidence[f.key] * 100)}%</Badge>)}
          </span>
          <input value={v[f.key] ?? ""} type={f.type === "number" ? "number" : "text"} step="0.01"
            onChange={(e) => setV({ ...v, [f.key]: e.target.value })}
            className={`mt-1 w-full rounded-lg border p-2 text-sm text-slate-900 ${problem(f.key).length ? "border-amber-500 bg-amber-50" : "border-slate-300"}`} />
          {problem(f.key).map((i, k) => <span key={k} className="text-amber-700">{i.message}</span>)}
        </label>
      ))}
      <label className="block text-xs font-medium text-slate-600">Payment status shown in the app
        <select value={v.status ?? "unknown"} onChange={(e) => setV({ ...v, status: e.target.value })}
          className="mt-1 w-full rounded-lg border border-slate-300 p-2 text-sm text-slate-900">
          {STATUSES.map((s) => <option key={s}>{s}</option>)}
        </select>
      </label>
      <Button type="submit" disabled={busy}>{cta}</Button>
    </form>
  );
}

export default function Evidence({ c, lang, onCase, onContinue }: {
  c: CaseView; lang: Lang; onCase: (c: CaseView) => void; onContinue?: () => void;
}) {
  const t = dict[lang];
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [showManual, setShowManual] = useState(false);

  async function run(fn: () => Promise<CaseView | { case: CaseView }>) {
    setBusy(true); setErr(null);
    try {
      const r = await fn();
      onCase("case" in r ? r.case : r);
    } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }

  return (
    <div className="space-y-3 p-3">
      <p className="text-sm text-slate-700">
        {c.case_type === "PAYMENT_ISSUE"
          ? "Upload the screenshot of each payment (for a double debit, both). Check every value, then confirm."
          : "Upload your payment screenshot. Rakshak reads it, but only you can confirm the values."}
      </p>
      <div className="flex flex-wrap gap-2">
        <label className="cursor-pointer rounded-xl bg-[#002970] px-4 py-2 text-sm font-semibold text-white hover:bg-[#001b4d]">
          📷 {t.upload}
          <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" className="hidden" disabled={busy}
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void run(() => api.upload(c.id, f)); }} />
        </label>
        <Button kind="ghost" onClick={() => setShowManual((s) => !s)}>✍️ {t.manual}</Button>
      </div>
      <ErrorBox message={err} />
      {busy && <p className="text-xs text-slate-500">{t.loading}</p>}
      {onContinue && c.state === "EVIDENCE_VERIFIED" && c.evidence.some((e) => e.confirmed) && (
        <div className="flex items-center justify-between gap-2 rounded-2xl bg-emerald-50 p-3 text-sm text-emerald-900 ring-1 ring-emerald-200">
          <span className="font-semibold">{t.evConfirmed}</span>
          <Button kind="ok" onClick={onContinue}>{t.goToChat}</Button>
        </div>
      )}

      {showManual && (
        <Card>
          <p className="mb-2 text-sm font-semibold">{t.manual}</p>
          <ValuesForm initial={{}} busy={busy} cta={t.confirm} onSubmit={(v) => void run(() => api.manual(c.id, {
            amount_inr: Number(v.amount_inr), utr: v.utr, payee_vpa: v.payee_vpa, timestamp_iso: v.timestamp_iso, status: v.status }))} />
        </Card>
      )}

      {c.evidence.map((ev) => (
        <Card key={ev.id}>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-sm font-semibold">{ev.source === "screenshot" ? "Screenshot" : "Entered by you"}</span>
            {ev.confirmed ? <Badge tone="green">Confirmed ✓</Badge> : <Badge tone="amber">Needs your confirmation</Badge>}
          </div>
          {ev.has_image && <img src={api.imageUrl(c.id, ev.id)} alt="payment screenshot" className="mb-2 max-h-48 rounded-lg ring-1 ring-slate-200" />}
          {ev.confirmed ? (
            <dl className="grid grid-cols-2 gap-1 text-sm">
              {Object.entries(ev.confirmed_values).filter(([k]) => k !== "payee_name").map(([k, val]) => (
                <div key={k} className="contents"><dt className="text-slate-500">{k}</dt><dd className="font-mono text-xs">{String(val)}</dd></div>))}
            </dl>
          ) : (
            <ValuesForm initial={ev.extracted} ev={ev} busy={busy} cta={t.confirm} onSubmit={(v) => void run(() => api.confirm(c.id, ev.id, {
              amount_inr: v.amount_inr === "" ? null : Number(v.amount_inr), utr: v.utr, payee_vpa: v.payee_vpa, timestamp_iso: v.timestamp_iso, status: v.status }))} />
          )}
        </Card>
      ))}
      {c.evidence.length === 0 && <p className="text-sm text-slate-500">No evidence yet.</p>}
    </div>
  );
}
