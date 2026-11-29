import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "./api";
import { dict } from "./i18n";
import Admin from "./screens/Admin";
import Audit from "./screens/Audit";
import Chat from "./screens/Chat";
import Check from "./screens/Check";
import Complaints from "./screens/Complaints";
import Evidence from "./screens/Evidence";
import Tracker from "./screens/Tracker";
import type { CaseType, CaseView, Lang, PublicConfig } from "./types";
import { Badge, Button, Card, ErrorBox, SandboxNote } from "./ui";

type Tab = "chat" | "evidence" | "complaints" | "tracker" | "audit";

function useHash(): [string, (h: string) => void] {
  const [h, setH] = useState(window.location.hash.replace("#", "") || "home");
  useEffect(() => { const f = () => setH(window.location.hash.replace("#", "") || "home"); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  return [h, (x) => { window.location.hash = x; }];
}

export default function App() {
  const [view, go] = useHash();
  const [lang, setLang] = useState<Lang>((localStorage.getItem("rakshak.lang") as Lang) || "en");
  const [cfg, setCfg] = useState<PublicConfig | null>(null);
  const [c, setC] = useState<CaseView | null>(null);
  const [tab, setTabState] = useState<Tab>(() => {
    const saved = localStorage.getItem("rakshak.tab") as Tab | null;
    return saved && ["chat", "evidence", "complaints", "tracker", "audit"].includes(saved) ? saved : "chat";
  });
  const setTab = useCallback((x: Tab) => { localStorage.setItem("rakshak.tab", x); setTabState(x); }, []);
  const [err, setErr] = useState<string | null>(null);
  const [searchId, setSearchId] = useState("");
  const [restoring, setRestoring] = useState(() => !!localStorage.getItem("rakshak.case"));
  const t = dict[lang];

  useEffect(() => { api.config().then(setCfg).catch((e) => setErr(errorText(e))); }, []);
  useEffect(() => { localStorage.setItem("rakshak.lang", lang); }, [lang]);
  useEffect(() => {
    const id = localStorage.getItem("rakshak.case");
    if (id && !c) {
      api.getCase(id).then(setC)
        .catch((e) => { if (e?.status === 404) localStorage.removeItem("rakshak.case"); })
        .finally(() => setRestoring(false));
    } else setRestoring(false);
  }, [c]);

  const start = useCallback(async (type: CaseType) => {
    setErr(null);
    try {
      const nc = await api.newCase(lang, type);
      localStorage.setItem("rakshak.case", nc.id); setC(nc); setTab("chat"); go("case");
    } catch (e) { setErr(errorText(e)); }
  }, [lang, go]);

  const tryExample = useCallback(async (type: CaseType) => {
    setErr(null);
    try {
      const r = type === "FRAUD" ? await api.demo.seedFraud() : await api.demo.seedPaymentIssue();
      localStorage.setItem("rakshak.case", r.case.id); setC(r.case); setTab("tracker"); go("case");
    } catch (e) { setErr(errorText(e)); }
  }, [go]);

  const openById = useCallback(async (id: string) => {
    setErr(null);
    try {
      const found = await api.getCase(id.trim());
      localStorage.setItem("rakshak.case", found.id); setC(found); setTab("tracker"); go("case");
    } catch (e) { setErr(errorText(e)); }
  }, [go]);

  const tabs: [Tab, string][] = [["chat", t.chat], ["evidence", t.evidence], ["complaints", t.complaints], ["tracker", t.tracker], ["audit", t.audit]];
  const clockOn = (c?.demo_clock_offset_hours ?? cfg?.demo_clock_offset_hours ?? 0) !== 0;

  return (
    <div className="mx-auto flex h-screen max-w-md flex-col bg-slate-50 shadow-xl">
      <header className="flex items-center justify-between bg-[#002970] px-4 py-3 text-white">
        <button onClick={() => go("home")} className="text-left"><div className="text-base font-bold">{t.appName}</div><div className="text-[11px] text-sky-200">{t.tagline}</div></button>
        <div className="flex items-center gap-2">
          <button onClick={() => setLang(lang === "en" ? "hi" : "en")} className="rounded-lg bg-white/15 px-2 py-1 text-xs font-semibold" aria-label={t.language}>{lang === "en" ? "हिं" : "EN"}</button>
          <button onClick={() => go(view === "admin" ? "home" : "admin")} className="rounded-lg bg-white/15 px-2 py-1 text-xs">Admin</button>
        </div>
      </header>
      {clockOn && <div className="bg-purple-600 px-3 py-1 text-center text-xs text-white">Demo clock is ahead by {c?.demo_clock_offset_hours ?? cfg?.demo_clock_offset_hours} hours</div>}

      <main className="min-h-0 flex-1 overflow-y-auto">
        {view === "admin" && <Admin onOpenCase={(nc) => { setC(nc); setTab("tracker"); go("case"); }} />}
        {view === "check" && <Check lang={lang} />}
        {view === "home" && (
          <div className="space-y-3 p-4">
            <ErrorBox message={err} />
            <div className="space-y-1">
              <Button className="w-full !py-4 text-left" onClick={() => void start("FRAUD")}><div className="text-base">🛡️ {t.homeFraud}</div><div className="text-xs font-normal opacity-80">{t.homeFraudSub}</div></Button>
              <button className="w-full text-center text-xs text-sky-700 underline" onClick={() => void tryExample("FRAUD")}>⚡ Try example (instant, no AI call)</button>
            </div>
            <div className="space-y-1">
              <Button className="w-full !py-4 text-left" onClick={() => void start("PAYMENT_ISSUE")}><div className="text-base">🔁 {t.homePay}</div><div className="text-xs font-normal opacity-80">{t.homePaySub}</div></Button>
              <button className="w-full text-center text-xs text-sky-700 underline" onClick={() => void tryExample("PAYMENT_ISSUE")}>⚡ Try example (instant, no AI call)</button>
            </div>
            <Button kind="ghost" className="w-full !py-4 text-left" onClick={() => go("check")}><div className="text-base">🔍 {t.homeCheck}</div><div className="text-xs font-normal text-slate-500">{t.homeCheckSub}</div></Button>
            {c && <Button kind="ghost" className="w-full" onClick={() => go("case")}>Continue case {c.id}</Button>}
            <Card className="space-y-2">
              <p className="text-sm font-semibold text-slate-800">Open a case by ID</p>
              <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (searchId.trim()) void openById(searchId); }}>
                <input value={searchId} onChange={(e) => setSearchId(e.target.value)} placeholder="e.g. da5170bcd0ec"
                  className="flex-1 rounded-lg border border-slate-300 p-2 text-sm" />
                <Button type="submit" disabled={!searchId.trim()}>Open</Button>
              </form>
            </Card>
            <Card className="space-y-1 text-xs text-slate-600">
              <p className="font-semibold text-slate-800">What is live and what is not</p>
              <div className="flex flex-wrap gap-1">
                {cfg && Object.entries(cfg.live).map(([k, v]) => <Badge key={k} tone={v ? "green" : "amber"}>{k.replace(/_/g, " ")}: {v ? "live" : "off"}</Badge>)}
              </div>
              {cfg && <SandboxNote>{cfg.sandbox_notice}</SandboxNote>}
            </Card>
          </div>
        )}
        {view === "case" && !c && restoring && <div className="p-4 text-sm text-slate-500">{t.loading}</div>}
        {view === "case" && !c && !restoring && <div className="p-4"><Button onClick={() => go("home")}>{t.newCase}</Button></div>}
        {view === "case" && c && (
          <div className="flex h-full flex-col">
            <nav className="flex shrink-0 overflow-x-auto border-b border-slate-200 bg-white text-sm">
              {tabs.map(([k, label]) => (
                <button key={k} onClick={() => setTab(k)} className={`flex-1 whitespace-nowrap px-3 py-2 ${tab === k ? "border-b-2 border-[#002970] font-semibold text-[#002970]" : "text-slate-500"}`}>{label}</button>))}
            </nav>
            <div className="flex items-center gap-2 bg-slate-100 px-3 py-1 text-[11px] text-slate-600">
              <Badge tone="blue">{c.case_type === "FRAUD" ? "Fraud" : "Payment issue"}</Badge><span>Case {c.id}</span><Badge>{c.state}</Badge>
            </div>
            {c.approvals.some((a) => a.status === "PENDING") && (
              <div role="status" className="shrink-0 bg-amber-50 px-3 py-2 text-xs text-amber-900 ring-1 ring-amber-200">
                ⏳ Waiting for reviewer approval: {c.approvals.filter((a) => a.status === "PENDING").map((a) => a.reason || a.action).join("; ")}.
                Complaints are prepared only after it is approved.
              </div>
            )}
            <div className="min-h-0 flex-1 overflow-y-auto">
              {tab === "chat" && <Chat c={c} lang={lang} onCase={setC} />}
              {tab === "evidence" && <Evidence c={c} lang={lang} onCase={setC} onContinue={() => setTab("chat")} />}
              {tab === "complaints" && <Complaints c={c} lang={lang} onCase={setC} />}
              {tab === "tracker" && <Tracker c={c} lang={lang} onCase={setC} />}
              {tab === "audit" && <Audit c={c} />}
            </div>
          </div>
        )}
      </main>
      <nav className="grid shrink-0 grid-cols-3 border-t border-slate-200 bg-white text-center text-xs">
        <button className="py-2" onClick={() => go("home")}>🏠<div>Home</div></button>
        <button className="py-2" onClick={() => go("check")}>🔍<div>{t.check}</div></button>
        <button className="py-2" onClick={() => go(c ? "case" : "home")}>📋<div>My case</div></button>
      </nav>
    </div>
  );
}
