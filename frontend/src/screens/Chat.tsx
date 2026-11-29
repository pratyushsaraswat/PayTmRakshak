import { useEffect, useRef, useState } from "react";
import { api, errorText } from "../api";
import { dict } from "../i18n";
import type { CaseView, Lang, ToolEvent } from "../types";
import { Badge, Button, ErrorBox } from "../ui";

const TOOL_LABEL: Record<string, string> = {
  set_case_details: "Saved your details", get_case_status: "Checked the case", request_hold: "Hold requested (sandbox)",
  check_payment_issue: "Checked the RBI refund deadline", prepare_complaints: "Prepared complaints", escalate_to_human: "Handed to a person",
};

export default function Chat({ c, lang, onCase }: { c: CaseView; lang: Lang; onCase: (c: CaseView) => void }) {
  const t = dict[lang];
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [events, setEvents] = useState<ToolEvent[]>([]);
  const [listening, setListening] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [c.messages.length, busy]);

  const closed = c.state === "RESOLVED" || c.state === "ESCALATED";

  async function send(msg: string) {
    if (!msg.trim() || busy) return;
    setBusy(true); setErr(null); setText("");
    try {
      const r = await api.message(c.id, msg.trim());
      setEvents(r.tool_events);
      onCase(r.case);
    } catch (e) {
      setErr(errorText(e));
      setText(msg);
    } finally { setBusy(false); }
  }

  function speak() {
    const SR = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;
    if (!SR) { setErr("Voice input is not supported in this browser. Please type instead."); return; }
    const rec = new SR();
    rec.lang = lang === "hi" ? "hi-IN" : "en-IN";
    rec.interimResults = false;
    rec.onstart = () => setListening(true);
    rec.onend = () => setListening(false);
    rec.onerror = () => { setListening(false); setErr("Could not hear you. Please type instead."); };
    rec.onresult = (ev: any) => setText((prev) => (prev ? prev + " " : "") + ev.results[0][0].transcript);
    rec.start();
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 space-y-2 overflow-y-auto p-3">
        {c.messages.length === 0 && (
          <p className="rounded-xl bg-sky-50 p-3 text-sm text-slate-700">
            {lang === "hi"
              ? "नमस्ते, मैं रक्षक हूँ। बताइए क्या हुआ। मैं आपसे बस ज़रूरी बातें पूछूँगा।"
              : "Hello, I'm Rakshak. Tell me what happened. I'll only ask for what I need."}
          </p>
        )}
        {c.messages.map((m, i) => (
          <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm pre ${
              m.role === "user" ? "bg-[#002970] text-white" : m.role === "system" ? "bg-amber-50 text-amber-900 ring-1 ring-amber-200" : "bg-white ring-1 ring-slate-200"}`}>
              {m.text}
            </div>
          </div>
        ))}
        {busy && <p className="text-xs text-slate-500">{t.loading}</p>}
        {events.length > 0 && (
          <div className="flex flex-wrap gap-1 pt-1">
            {events.map((e, i) => (
              <Badge key={i} tone={e.blocked ? "amber" : e.ok === false ? "red" : "green"}>
                {e.blocked ? "Blocked: " : ""}{TOOL_LABEL[e.tool] ?? e.tool}
              </Badge>
            ))}
          </div>
        )}
        <div ref={endRef} />
      </div>
      <div className="space-y-2 border-t border-slate-200 bg-white p-3">
        <ErrorBox message={err} />
        {closed ? (
          <p className="text-center text-sm text-slate-600">Case {c.state === "ESCALATED" ? "handed to a person" : "resolved"}.</p>
        ) : (
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void send(text); }}>
            <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2} placeholder={t.typeHere}
              className="flex-1 resize-none rounded-xl border border-slate-300 p-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-400" />
            <div className="flex flex-col gap-1">
              <Button type="submit" disabled={busy || !text.trim()}>{t.send}</Button>
              <Button kind="ghost" onClick={speak} disabled={busy}>{listening ? t.listening : `🎤 ${t.mic}`}</Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
