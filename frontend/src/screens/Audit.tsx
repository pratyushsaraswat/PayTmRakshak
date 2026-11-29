import { useEffect, useState } from "react";
import { api, errorText } from "../api";
import type { Audit as A, CaseView } from "../types";
import { Badge, Card, ErrorBox } from "../ui";

export default function Audit({ c }: { c: CaseView }) {
  const [a, setA] = useState<A | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.audit(c.id).then(setA).catch((e) => setErr(errorText(e))); }, [c.id, c.state, c.messages.length, c.complaints.length]);
  return (
    <div className="space-y-3 p-3">
      <ErrorBox message={err} />
      {a && (
        <Card>
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold">Tamper check</span>
            {a.chain_ok && a.state_matches_log ? <Badge tone="green">Chain verified ✓</Badge> : <Badge tone="red">Broken at #{a.first_broken_seq ?? "?"}</Badge>}
          </div>
          <p className="mt-1 text-xs text-slate-500">Every step is recorded with the hash of the step before it. Changing any past entry breaks the chain.</p>
        </Card>
      )}
      <ol className="space-y-1">
        {a?.events.map((e) => (
          <li key={e.seq} className="rounded-lg bg-white p-2 text-xs ring-1 ring-slate-200">
            <div className="flex items-center justify-between"><b>#{e.seq} {e.type}</b><span className="text-slate-500">{e.actor} · {e.ts.slice(11, 19)}</span></div>
            <div className="font-mono text-[10px] text-slate-400">{e.hash.slice(0, 16)}… ← {e.prev_hash.slice(0, 8)}…</div>
            {e.type === "tool_blocked" && <div className="text-amber-700">Refused: {String(e.payload.reason)}</div>}
          </li>
        ))}
      </ol>
    </div>
  );
}
