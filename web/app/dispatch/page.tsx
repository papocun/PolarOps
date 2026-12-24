"use client";

import { ArrowUp, Plus } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Proposal } from "@/components/approval";
import { PageHead, useStatus } from "@/components/shell";
import { Disclosure, Panel, State, type Tone } from "@/components/ui";
import { call, sessionId, useApi, type Answer, type Approval, type AuditRequest, type Evidence } from "@/lib/api";
import { words } from "@/lib/format";

type Turn = { question: string; answer?: Answer; error?: string };

const STARTERS = [
  "Is SHP-0002 within its temperature limits, and what does policy require?",
  "Which shipments are active right now?",
  "Show the open incidents",
  "What temperature must chilled goods be kept at?",
];
const STATUS: Record<string, [Tone, string]> = {
  ok: ["good", "Grounded in evidence"],
  unverified: ["warn", "Citations not verified"],
  clarification: ["info", "Needs clarification"],
  insufficient: ["warn", "Not enough evidence"],
  quota_exceeded: ["crit", "Free quota exhausted"],
  llm_unavailable: ["crit", "Model unavailable"],
  withheld: ["crit", "Withheld: audit failed"],
};

export default function Dispatch() {
  const status = useStatus();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const approvals = useApi<Approval[]>("/approvals");
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    try {
      setTurns(JSON.parse(sessionStorage.getItem("polarops.turns") ?? "[]"));
    } catch {
      setTurns([]);
    }
    const asked = new URLSearchParams(window.location.search).get("q");
    if (asked) setDraft(asked);
  }, []);
  const remember = useCallback((next: Turn[]) => {
    setTurns(next);
    sessionStorage.setItem("polarops.turns", JSON.stringify(next.filter((t) => t.answer)));
  }, []);

  async function ask(question: string) {
    const text = question.trim();
    if (!text || busy) return;
    const before = turns;
    setDraft("");
    setBusy(true);
    setTurns([...before, { question: text }]);
    requestAnimationFrame(() => end.current?.scrollIntoView({ block: "end" }));
    try {
      const answer = await call<Answer>("/ask", { method: "POST", body: JSON.stringify({ session_id: sessionId(), question: text }) });
      remember([...before, { question: text, answer }]);
      void approvals.reload();
    } catch (failure) {
      remember([...before, { question: text, error: failure instanceof Error ? failure.message : "request failed" }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col">
      <PageHead title="Dispatch" note={status?.offline ? "Offline demo: no language model" : status ? `Model ${status.provider}` : undefined}>
        <button
          className="btn"
          disabled={busy || turns.length === 0}
          onClick={() => {
            sessionId(true);
            remember([]);
          }}
        >
          <Plus size={14} /> New session
        </button>
      </PageHead>
      <div className="page w-full flex-1 space-y-8">
        {turns.length === 0 && (
          <div className="max-w-2xl pt-6">
            <h2 className="text-lg font-semibold">Ask about a shipment or a policy</h2>
            <p className="meta mt-1">Each answer lists the records, rule findings and policy passages it rests on.</p>
            <Panel className="mt-4">
              {STARTERS.map((s) => (
                <button key={s} className="row" onClick={() => ask(s)}>{s}</button>
              ))}
            </Panel>
          </div>
        )}
        {turns.map((turn, i) => (
          <article key={i} className="space-y-3">
            <h2 className="border-l-2 border-signal pl-3 text-base font-medium">{turn.question}</h2>
            {turn.answer ? (
              <Report answer={turn.answer} approvals={approvals.data ?? []} onDecided={approvals.reload} />
            ) : turn.error ? (
              <p role="alert"><State tone="crit">The request failed: {turn.error}</State></p>
            ) : (
              <Working />
            )}
          </article>
        ))}
        <div ref={end} />
      </div>
      <form
        className="sticky bottom-0 border-t border-line bg-bg px-6 py-3"
        onSubmit={(event) => {
          event.preventDefault();
          void ask(draft);
        }}
      >
        <div className="flex max-w-5xl items-end gap-2">
          <textarea
            className="input"
            rows={2}
            maxLength={2000}
            aria-label="Question"
            placeholder="Is SHP-0002 within its limits? Enter sends, Shift+Enter adds a line."
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void ask(draft);
              }
            }}
          />
          <button className="btn btn-primary h-[58px]!" disabled={busy || !draft.trim()} aria-label="Send">
            <ArrowUp size={16} />
          </button>
        </div>
      </form>
    </div>
  );
}

/** Shows only the tool events the audit log actually holds. */
function Working() {
  const [events, setEvents] = useState<AuditRequest | null>(null);
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const timer = setInterval(async () => {
      setSeconds(Math.round((Date.now() - started) / 1000));
      try {
        const found = await call<{ request: AuditRequest | null }>(`/progress?session_id=${sessionId()}`);
        if (found.request?.state === "incomplete") setEvents(found.request);
      } catch {
        /* progress is optional; the answer reports its own errors */
      }
    }, 2000);
    return () => clearInterval(timer);
  }, []);
  return (
    <div role="status" aria-busy="true" className="panel panel-body max-w-xl space-y-1">
      <p className="font-medium">Waiting for the answer <span className="num text-muted">{seconds}s</span></p>
      {events?.tools.map((tool, i) => (
        <p key={i} className="enter"><State tone="info">Called {words(tool)}</State></p>
      ))}
      <p className="meta">The free tier can take up to a minute.</p>
    </div>
  );
}

function Report({ answer, approvals, onDecided }: { answer: Answer; approvals: Approval[]; onDecided: () => void }) {
  const [shown, setShown] = useState<string | null>(null);
  const byId = new Map(answer.evidence.map((e) => [e.id, e]));
  const [tone, label] = STATUS[answer.status] ?? (["muted", answer.status] as [Tone, string]);
  const group = (...kinds: string[]) => answer.evidence.filter((e) => kinds.includes(e.kind));
  const records = group("shipment", "reading", "fleet", "incident");
  const policy = group("policy");
  const weather = group("weather");
  const cited = policy.filter((e) => answer.cited.includes(e.id));
  const source = shown ? byId.get(shown) : undefined;
  const finding = shown ? answer.findings.find((f) => f.id === shown) : undefined;

  const linked = (text: string) =>
    text.split(/(\[[A-Z]\d+(?:\s*,\s*[A-Z]\d+)*\])/).map((part, i) => {
      if (!/^\[[A-Z]\d/.test(part)) return part;
      return part.slice(1, -1).split(/\s*,\s*/).map((id) =>
        byId.has(id) || answer.findings.some((f) => f.id === id) ? (
          <button key={`${i}${id}`} type="button" className="cite" aria-pressed={shown === id} onClick={() => setShown(shown === id ? null : id)}>{id}</button>
        ) : (
          <span key={`${i}${id}`} className="meta">[{id}]</span>
        ),
      );
    });

  return (
    <div className="enter grid max-w-6xl items-start gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
      <div className="space-y-4">
        <section>
          <p className="mb-1 flex flex-wrap gap-3"><State tone={tone}>{label}</State><span className="meta">{answer.model}</span></p>
          <p className="text-[15px] leading-relaxed whitespace-pre-wrap">{linked(answer.summary)}</p>
          {(source || finding) && (
            <div className="enter mt-2 border-l-2 border-signal bg-surface px-3 py-2">
              <p className="meta">[{shown}] {source?.citation ?? source?.kind ?? "rule finding"}</p>
              <p className="doc">{source?.text ?? finding?.detail}</p>
            </div>
          )}
        </section>
        {answer.findings.length > 0 && (
          <Panel title="Compliance findings">
            {answer.findings.map((f) => (
              <div key={f.id} className="border-b border-line px-3.5 py-2.5 last:border-0">
                <State tone={f.kind === "temperature" ? "crit" : "warn"}>
                  {f.kind === "temperature" ? "Temperature breach" : f.kind === "late" ? "Late arrival" : "Unknown"}
                </State>
                <p className="mt-1">{f.detail}</p>
                <p className="meta">{f.id}, rule {f.rule_id} v{f.rule_version}{f.doc_id && `, ${f.doc_id}`}{f.doc_id && !f.policy_verified && ", policy unverified"}</p>
              </div>
            ))}
          </Panel>
        )}
        {(answer.recommendations.length > 0 || answer.approvals.length > 0) && (
          <Panel title="Recommended actions" aside="A person decides">
            <div className="panel-body space-y-2">
              {answer.recommendations.map((r, i) => (
                <p key={i}>{r.text} {linked(`[${r.evidence.join(", ")}]`)}</p>
              ))}
              {answer.approvals.map((a) => (
                <Proposal
                  key={a.approval_id}
                  approval={{ ...a, status: approvals.find((x) => x.approval_id === a.approval_id)?.status ?? "pending" }}
                  onDecided={onDecided}
                />
              ))}
            </div>
          </Panel>
        )}
        {answer.missing.length > 0 && (
          <Panel title="Uncertain or unavailable">
            <ul className="panel-body list-disc space-y-1 pl-8">
              {answer.missing.map((m, i) => <li key={i}>{m}</li>)}
            </ul>
          </Panel>
        )}
      </div>
      <aside className="space-y-2">
        {policy.length > 0 && (
          <Panel title={cited.length ? "Sources cited" : "Retrieved, not cited"}>
            {(cited.length ? cited : policy).map((e) => (
              <button key={e.id} className="row" aria-selected={shown === e.id} onClick={() => setShown(shown === e.id ? null : e.id)}>
                <span className="cite">{e.id}</span> <span className="text-[13px]">{e.citation}</span>
              </button>
            ))}
          </Panel>
        )}
        <Items label="Shipment evidence" items={records} />
        <Items label="Policy passages" items={policy} />
        <Items label="Weather" items={weather} />
        {answer.trace.length > 0 && (
          <Disclosure label={`Tool calls (${answer.trace.length})`}>
            <div className="space-y-2">
              {answer.trace.map((t, i) => (
                <div key={i}>
                  <p className="num text-[13px]">{t.tool}</p>
                  <pre className="json">{JSON.stringify({ arguments: t.args, result: t.result }, null, 2)}</pre>
                </div>
              ))}
            </div>
          </Disclosure>
        )}
      </aside>
    </div>
  );
}

function Items({ label, items }: { label: string; items: Evidence[] }) {
  if (!items.length) return null;
  return (
    <Disclosure label={`${label} (${items.length})`}>
      <ul className="space-y-2">
        {items.map((e) => (
          <li key={e.id}>
            <p className="meta">{e.id}, {e.citation ?? e.kind}</p>
            <p className="doc">{e.text}</p>
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}
