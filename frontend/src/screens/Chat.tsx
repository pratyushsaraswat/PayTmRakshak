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
  const [transcribing, setTranscribing] = useState(false);
  const [soundOn, setSoundOn] = useState(() => {
    try { return localStorage.getItem("rakshak.sound") !== "off"; } catch { return true; }
  });
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const endRef = useRef<HTMLDivElement>(null);
  const spokenCountRef = useRef(0);
  const spokenCaseIdRef = useRef(c.id);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [c.messages.length, busy]);

  const closed = c.state === "RESOLVED" || c.state === "ESCALATED";

  function speakOut(msg: string) {
    if (!soundOn || !msg.trim() || typeof window === "undefined" || !("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(msg);
      u.lang = lang === "hi" ? "hi-IN" : "en-IN";
      const voice = window.speechSynthesis.getVoices().find((v) => v.lang === u.lang) ?? window.speechSynthesis.getVoices().find((v) => v.lang.startsWith(lang));
      if (voice) u.voice = voice;
      window.speechSynthesis.speak(u);
    } catch (e) { console.error("[tts] speak failed", e); }
  }

  function toggleSound() {
    setSoundOn((prev) => {
      const next = !prev;
      try { localStorage.setItem("rakshak.sound", next ? "on" : "off"); } catch { /* ignore */ }
      if (!next) window.speechSynthesis?.cancel();
      return next;
    });
  }

  // Speak the static greeting once, and every new assistant reply as it arrives.
  useEffect(() => {
    if (spokenCaseIdRef.current !== c.id) { spokenCaseIdRef.current = c.id; spokenCountRef.current = 0; }
    if (c.messages.length === 0) {
      if (spokenCountRef.current === 0) {
        spokenCountRef.current = -1; // marker: greeting spoken, no real messages yet
        speakOut(lang === "hi" ? "नमस्ते, मैं रक्षक हूँ। बताइए क्या हुआ। मैं आपसे बस ज़रूरी बातें पूछूँगा।" : "Hello, I'm Rakshak. Tell me what happened. I'll only ask for what I need.");
      }
      return;
    }
    for (let i = Math.max(spokenCountRef.current, 0); i < c.messages.length; i++) {
      if (c.messages[i].role === "assistant") speakOut(c.messages[i].text);
    }
    spokenCountRef.current = c.messages.length;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c.messages.length, soundOn]);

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
              <Button kind="ghost" onClick={toggleSound}>{soundOn ? `🔊 ${t.soundOn}` : `🔇 ${t.soundOff}`}</Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
