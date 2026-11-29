import type { ReactNode } from "react";

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-2xl bg-white p-4 shadow-sm ring-1 ring-slate-200 ${className}`}>{children}</div>;
}

export function Button({ children, onClick, kind = "primary", disabled, type = "button", className = "" }: {
  children: ReactNode; onClick?: () => void; kind?: "primary" | "ghost" | "danger" | "ok"; disabled?: boolean; type?: "button" | "submit"; className?: string;
}) {
  const styles = {
    primary: "bg-[#002970] text-white hover:bg-[#001b4d]",
    ghost: "bg-white text-[#002970] ring-1 ring-slate-300 hover:bg-slate-50",
    danger: "bg-red-600 text-white hover:bg-red-700",
    ok: "bg-emerald-600 text-white hover:bg-emerald-700",
  }[kind];
  return (
    <button type={type} disabled={disabled} onClick={onClick}
      className={`rounded-xl px-4 py-2 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50 ${styles} ${className}`}>
      {children}
    </button>
  );
}

export function Badge({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "green" | "amber" | "red" | "blue" }) {
  const tones = {
    slate: "bg-slate-100 text-slate-700", green: "bg-emerald-100 text-emerald-800", amber: "bg-amber-100 text-amber-800",
    red: "bg-red-100 text-red-800", blue: "bg-sky-100 text-sky-800",
  }[tone];
  return <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${tones}`}>{children}</span>;
}

export function ErrorBox({ message }: { message: string | null }) {
  if (!message) return null;
  return <div role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-800 ring-1 ring-red-200">{message}</div>;
}

export function SandboxNote({ children }: { children: ReactNode }) {
  return <div className="rounded-xl bg-amber-50 p-2 text-xs text-amber-900 ring-1 ring-amber-200">⚠️ {children}</div>;
}

export function fmtSecs(s: number | null): string {
  if (s === null) return "–";
  const m = Math.floor(s / 60);
  return m > 0 ? `${m}m ${s % 60}s` : `${s}s`;
}
