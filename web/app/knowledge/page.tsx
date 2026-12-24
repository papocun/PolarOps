"use client";

import { RefreshCw, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { PageHead } from "@/components/shell";
import { Empty, Failure, Loading, Panel, State } from "@/components/ui";
import { call, useApi, type Knowledge, type SyncReport } from "@/lib/api";
import { stamp } from "@/lib/format";

export default function KnowledgePage() {
  const { data, error, reload } = useApi<Knowledge>("/knowledge");
  const [picked, setPicked] = useState<string | null>(null);
  const [step, setStep] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string[] } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const doc = data?.documents.find((d) => d.doc_id === picked) ?? data?.documents[0];

  async function index() {
    setStep("Indexing: parsing, chunking and embedding run as one step");
    const r = await call<SyncReport>("/knowledge/index", { method: "POST" });
    const lines = [
      `${r.published.length} published, ${r.unchanged} unchanged, ${r.withdrawn.length} withdrawn, ${r.pending.length} pending.`,
      `${r.embedded} passages embedded, ${r.upserted} upserted, ${r.removed} removed.`,
      ...r.published.map((d) => `Published: ${d}`),
      ...r.errors,
    ];
    setResult({ ok: r.errors.length === 0 && r.pending.length === 0, text: lines });
  }

  async function run(work: () => Promise<void>) {
    setResult(null);
    try {
      await work();
      await reload();
    } catch (failure) {
      setResult({ ok: false, text: [failure instanceof Error ? failure.message : "failed"] });
    } finally {
      setStep("");
    }
  }

  async function upload(file: File) {
    await run(async () => {
      setStep(`Uploading ${file.name}`);
      const body = new FormData();
      body.append("file", file);
      try {
        await call("/knowledge/upload", { method: "POST", body });
      } catch (failure) {
        const exists = failure instanceof Error && failure.message.includes("already exists");
        if (!exists || !window.confirm(`Replace the existing ${file.name}?`)) throw failure;
        const version = window.prompt("Version of the new file (for example 4)");
        const from = version && window.prompt("Effective from (YYYY-MM-DD)");
        if (!version || !from) throw new Error("not replaced: a version and effective date are required");
        body.append("version", version);
        body.append("effective_from", from);
        await call("/knowledge/upload?replace=true", { method: "POST", body });
      }
      await index();
    });
  }

  return (
    <>
      <PageHead title="Knowledge" note={data ? `${data.documents.length} documents indexed` : undefined}>
        <input ref={input} type="file" hidden accept=".pdf,.md,.txt,.csv,.xlsx" onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void upload(file);
        }} />
        <button className="btn" disabled={Boolean(step)} onClick={() => input.current?.click()}>
          <Upload size={14} /> Upload
        </button>
        <button className="btn btn-primary" disabled={Boolean(step)} onClick={() => run(index)}>
          <RefreshCw size={14} /> Re-index
        </button>
      </PageHead>
      <div className="page space-y-3">
        {step && <p role="status" className="enter"><State tone="info">{step}</State></p>}
        {result && (
          <div role={result.ok ? "status" : "alert"} className="panel panel-body enter">
            <State tone={result.ok ? "good" : "crit"}>{result.ok ? "Done" : "Not completed"}</State>
            {result.text.map((line, i) => <p key={i} className="meta">{line}</p>)}
          </div>
        )}
        {error && <Failure error={error} retry={reload} />}
        {!data && !error && <Loading />}
        {data && data.not_indexed.length > 0 && (
          <p><State tone="warn">Not indexed: {data.not_indexed.join(", ")}</State></p>
        )}
        {data && (
          <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
            <Panel className="overflow-x-auto">
              <table className="table">
                <thead>
                  <tr><th>Document and source</th><th>Format</th><th>Version</th><th className="r">Passages</th><th>Indexed (UTC)</th><th>Status</th></tr>
                </thead>
                <tbody>
                  {data.documents.map((d) => (
                    <tr key={`${d.doc_id}${d.revision}`} tabIndex={0} className={doc?.doc_id === d.doc_id ? "bg-raised" : ""} onClick={() => setPicked(d.doc_id)} onKeyDown={(e) => e.key === "Enter" && setPicked(d.doc_id)}>
                      <td>{d.title}<span className="meta num block">{d.doc_id}</span></td>
                      <td className="num uppercase">{d.format}</td>
                      <td className="num">{d.version || "not stated"}</td>
                      <td className="r num">{d.passages.length}</td>
                      <td className="num">{d.indexed_at ? stamp(d.indexed_at).replace(" UTC", "").split(",")[0] : "not recorded"}</td>
                      <td><State tone="good">Indexed</State></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {data.documents.length === 0 && <Empty title="No documents indexed" hint="Upload a policy or re-index the folder." />}
            </Panel>
            {doc && (
              <Panel key={doc.doc_id} title={doc.title} aside={`effective ${doc.effective_from}${doc.synthetic ? ", synthetic" : ""}`} className="enter xl:sticky xl:top-16 xl:max-h-[calc(100dvh-5rem)] xl:overflow-y-auto">
                {doc.passages.map((p) => (
                  <div key={p.chunk_id} className="border-b border-line px-3.5 py-2.5 last:border-0">
                    <p className="meta">
                      {p.section?.join(" > ") || "No section"}
                      {p.page ? `, page ${p.page}` : ""}
                      {p.row_from ? `, from line ${p.row_from}` : ""}
                    </p>
                    <p className="doc mt-1">{p.text}</p>
                  </div>
                ))}
              </Panel>
            )}
          </div>
        )}
      </div>
    </>
  );
}
