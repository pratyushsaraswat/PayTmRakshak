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
  const draftKey = `rakshak.draft.${c.id}`;
  const eventsKey = `rakshak.events.${c.id}`;
  const [text, setText] = useState(() => localStorage.getItem(draftKey) ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [events, setEvents] = useState<ToolEvent[]>(() => {
    try { return JSON.parse(localStorage.getItem(eventsKey) ?? "[]"); } catch { return []; }
  });
  useEffect(() => { if (text) localStorage.setItem(draftKey, text); else localStorage.removeItem(draftKey); }, [text, draftKey]);
  useEffect(() => { localStorage.setItem(eventsKey, JSON.stringify(events)); }, [events, eventsKey]);
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [c.messages.length, busy, c.state]);

  const closed = c.state === "RESOLVED" || c.state === "ESCALATED";

  // Confirming evidence happens on another tab and does not wake the agent, so offer one tap to carry on.
  const lastUser = [...c.messages].reverse().find((m) => m.role === "user")?.text;
  const alreadyNudged = lastUser === dict.en.continueMsg || lastUser === dict.hi.continueMsg;
  const showContinue = !closed && !busy && c.state === "EVIDENCE_VERIFIED" && !alreadyNudged
    && c.evidence.some((e) => e.confirmed) && !c.approvals.some((a) => a.status === "PENDING");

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

  const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];

  async function startRecording() {
    setErr(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setErr("Voice input is not supported in this browser. Please type instead.");
      return;
    }
    const mimeType = MIME_CANDIDATES.find((m) => MediaRecorder.isTypeSupported(m));
    if (!mimeType) {
      setErr("This browser can't record audio in a format Rakshak can transcribe. Please type instead.");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e: any) {
      console.error("[voice] getUserMedia failed", e);
      setErr(e?.name === "NotAllowedError"
        ? "Microphone access is blocked. Allow it for this site in your browser settings."
        : "Could not access the microphone. Check it's connected and not used by another app.");
      return;
    }
    console.log("[voice] recording started", { mimeType, lang });
    chunksRef.current = [];
    const rec = new MediaRecorder(stream, { mimeType });
    rec.ondataavailable = (ev) => { if (ev.data.size > 0) chunksRef.current.push(ev.data); };
    rec.onstop = () => {
      stream.getTracks().forEach((tr) => tr.stop());
      void transcribe(new Blob(chunksRef.current, { type: mimeType }), mimeType);
    };
    recorderRef.current = rec;
    rec.start();
    setListening(true);
  }

  function stopRecording() {
    recorderRef.current?.stop();
    setListening(false);
  }

  async function transcribe(blob: Blob, mimeType: string) {
    console.log("[voice] recording stopped, uploading", { bytes: blob.size, mimeType });
    setTranscribing(true);
    try {
      const { text: heard } = await api.transcribe(blob, mimeType, lang);
      console.log("[voice] transcript", heard);
      if (heard.trim()) setText((prev) => (prev ? prev + " " : "") + heard.trim());
      else setErr("Didn't catch any speech. Try again and speak right after recording starts.");
    } catch (e) {
      console.error("[voice] transcription request failed", e);
      setErr(errorText(e));
    } finally {
      setTranscribing(false);
    }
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
        {showContinue && (
          <div className="space-y-2 rounded-2xl bg-emerald-50 p-3 text-sm text-emerald-900 ring-1 ring-emerald-200">
            <p className="font-semibold">{t.evConfirmed}</p>
            <p>{c.case_type === "PAYMENT_ISSUE" ? t.continuePay : t.continueFraud}</p>
            <Button kind="ok" onClick={() => void send(t.continueMsg)}>{t.continueBtn} →</Button>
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
              <Button kind="ghost" onClick={() => (listening ? stopRecording() : void startRecording())} disabled={busy || transcribing}>
                {listening ? "⏹ Stop" : transcribing ? "…" : `🎤 ${t.mic}`}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
