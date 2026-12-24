"use client";

import { RotateCw } from "lucide-react";
import { useState } from "react";
import { PageHead } from "@/components/shell";
import { Disclosure, Empty, Failure, Loading, State, type Tone } from "@/components/ui";
import { useApi, type AuditRequest } from "@/lib/api";
import { clock, stamp, words } from "@/lib/format";

const STATE: Record<AuditRequest["state"], [Tone, string]> = {
  ok: ["good", "OK"], unverified: ["warn", "Unverified"], error: ["crit", "Error"], incomplete: ["muted", "Incomplete"],
};

export default function Audit() {
  const { data, error, loading, reload } = useApi<AuditRequest[]>("/audit");
  const [search, setSearch] = useState("");
  const [session, setSession] = useState("");
  const sessions = [...new Set((data ?? []).map((r) => r.session_id))];
  const found = (data ?? []).filter(
    (r) => (!session || r.session_id === session) && JSON.stringify(r).toLowerCase().includes(search.trim().toLowerCase()),
  );

  return (
    <>
      <PageHead title="Audit" note="Requests, tool calls and decisions, newest first">
        <button className="btn" onClick={reload} disabled={loading}><RotateCw size={14} /> Refresh</button>
      </PageHead>
      <div className="page max-w-5xl! space-y-2">
        <div className="flex flex-wrap gap-2">
          <input className="input flex-1!" aria-label="Search audit log" placeholder="Shipment, tool or text" value={search} onChange={(e) => setSearch(e.target.value)} />
          <select className="input num w-56!" aria-label="Session" value={session} onChange={(e) => setSession(e.target.value)}>
            <option value="">All sessions</option>
            {sessions.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
        {error && <Failure error={error} retry={reload} />}
        {!data && !error && <Loading />}
        {data && found.length === 0 && <Empty title="No audit event matches" />}
        {found.slice(0, 50).map((r) => (
          <Disclosure
            key={r.request_id}
            label={
              <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3">
                <span className="w-24"><State tone={STATE[r.state][0]}>{STATE[r.state][1]}</State></span>
                <span className="num meta">{stamp(r.at)}</span>
                <span className="min-w-0 flex-1 truncate">{r.title}</span>
                <span className="meta num">{r.tools.join(", ") || "no tools"}</span>
              </span>
            }
          >
            <p className="meta num mb-3">Session {r.session_id}, request {r.request_id}</p>
            <ol className="space-y-3 border-l border-line pl-4">
              {r.events.map((e) => (
                <li key={e.audit_id}>
                  <p className="text-[13px] font-medium first-letter:uppercase">
                    {words(e.type)} <span className="num text-signal">{e.tool}</span> <span className="meta num">{clock(e.at)}</span>
                  </p>
                  {[["Input", e.input], ["Output", e.output]].map(([label, value]) =>
                    value === null ? null : (
                      <details key={String(label)} className="mt-1">
                        <summary className="meta">{String(label)}</summary>
                        <pre className="json mt-1">{JSON.stringify(value, null, 2)}</pre>
                      </details>
                    ),
                  )}
                </li>
              ))}
            </ol>
          </Disclosure>
        ))}
        {found.length > 50 && <p className="meta">Showing the 50 newest matches. Narrow the search.</p>}
      </div>
    </>
  );
}
