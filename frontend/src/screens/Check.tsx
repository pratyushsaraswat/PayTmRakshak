import { useState } from "react";
import { api, errorText } from "../api";
import { dict } from "../i18n";
import type { CheckResult, Lang } from "../types";
import { Badge, Button, Card, ErrorBox } from "../ui";

const TONE = {
  green: { bg: "bg-emerald-50 ring-emerald-300", head: "text-emerald-800", dot: "🟢" },
  yellow: { bg: "bg-amber-50 ring-amber-300", head: "text-amber-800", dot: "🟡" },
  red: { bg: "bg-red-50 ring-red-300", head: "text-red-800", dot: "🔴" },
};

export default function Check({ lang }: { lang: Lang }) {
  const t = dict[lang];
  const [upi, setUpi] = useState("");
  const [msg, setMsg] = useState("");
  const [shop, setShop] = useState("");
  const [r, setR] = useState<CheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function go() {
    setBusy(true); setErr(null);
    try { setR(await api.check({ upi_id: upi || undefined, message: msg || undefined, shop_name: shop || undefined })); }
    catch (e) { setErr(errorText(e)); setR(null); } finally { setBusy(false); }
  }

  async function tryExample() {
    setBusy(true); setErr(null);
    try {
      const { message } = await api.demo.checkExample();
      setUpi(""); setShop(""); setMsg(message);
      setR(await api.check({ message }));
    } catch (e) { setErr(errorText(e)); setR(null); } finally { setBusy(false); }
  }
  const tone = r ? TONE[r.band] : null;
  return (
    <div className="space-y-3 p-3">
      <Card className="space-y-2">
        <label className="block text-xs font-medium text-slate-600">{t.upiId}
          <input value={upi} onChange={(e) => setUpi(e.target.value)} placeholder="name@bank" className="mt-1 w-full rounded-lg border border-slate-300 p-2 text-sm text-slate-900" /></label>
        <label className="block text-xs font-medium text-slate-600">{t.message}
          <textarea value={msg} onChange={(e) => setMsg(e.target.value)} rows={3} className="mt-1 w-full rounded-lg border border-slate-300 p-2 text-sm text-slate-900" /></label>
        <label className="block text-xs font-medium text-slate-600">{t.shop}
          <input value={shop} onChange={(e) => setShop(e.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 p-2 text-sm text-slate-900" /></label>
        <div className="flex gap-2">
          <Button onClick={() => void go()} disabled={busy || !(upi || msg || shop)}>{busy ? t.loading : t.check}</Button>
          <Button kind="ghost" onClick={() => void tryExample()} disabled={busy}>⚡ Try example</Button>
        </div>
      </Card>
      <ErrorBox message={err} />
      {r && tone && (
        <div className={`space-y-2 rounded-2xl p-4 ring-1 ${tone.bg}`}>
          <div className="flex items-center justify-between">
            <p className={`text-lg font-bold ${tone.head}`}>{tone.dot} {lang === "hi" ? r.headline_hi : r.headline_en}</p>
            <div className="text-center"><div className="text-2xl font-bold">{r.trust_score}</div><div className="text-[10px] uppercase text-slate-500">trust score</div></div>
          </div>
          {r.registry && r.registry.status !== "none" && (
            <p className="rounded-lg bg-white/70 p-2 text-sm font-semibold">⚠️ {r.registry.label}{r.registry.total_reported_inr ? ` · ₹${r.registry.total_reported_inr.toLocaleString("en-IN")} reported` : ""} (last {r.registry.window_days} days)</p>)}
          {r.reasons.length > 0 && <ul className="list-disc space-y-1 pl-5 text-sm">{r.reasons.map((x) => <li key={x.key}>{lang === "hi" ? x.hi : x.en}</li>)}</ul>}
          {r.positives.length > 0 && <ul className="list-disc space-y-1 pl-5 text-sm text-emerald-800">{r.positives.map((x) => <li key={x.key}>{lang === "hi" ? x.hi : x.en}</li>)}</ul>}
          <div className="rounded-lg bg-white/70 p-2 text-xs text-slate-600">
            <p><b>Checked:</b> {r.checked.join(", ") || "nothing"}</p>
            {r.not_checked.length > 0 && <p className="mt-1"><Badge tone="amber">{t.notChecked}</Badge> {r.not_checked.join(" · ")}</p>}
            <p className="mt-1">A trust check reduces risk; it cannot guarantee a payment is safe.</p>
          </div>
        </div>
      )}
    </div>
  );
}
