"use client";

import { ChevronRight, RotateCw } from "lucide-react";
import type { ReactNode } from "react";

export type Tone = "good" | "warn" | "crit" | "info" | "muted";

const COLOUR: Record<Tone, string> = {
  good: "text-good", warn: "text-warn", crit: "text-crit", info: "text-info", muted: "text-muted",
};

/** Status is never colour alone: each tone has its own shape and a word. */
export function State({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-medium ${COLOUR[tone]}`}>
      <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true" fill="currentColor">
        {tone === "crit" ? <rect width="8" height="8" /> : tone === "warn" ? <path d="M4 0 8 8H0Z" /> : tone === "muted" ? (
          <circle cx="4" cy="4" r="3" fill="none" stroke="currentColor" strokeWidth="1.5" />
        ) : (
          <circle cx="4" cy="4" r="4" />
        )}
      </svg>
      {children}
    </span>
  );
}

export function Panel({ title, aside, children, className = "" }: {
  title?: string; aside?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={`panel ${className}`}>
      {title && (
        <header className="panel-head">
          <h2>{title}</h2>
          {aside && <div className="meta">{aside}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function Empty({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="px-4 py-8 text-center">
      <p className="font-medium">{title}</p>
      {hint && <p className="meta mt-1">{hint}</p>}
    </div>
  );
}

export function Failure({ error, retry }: { error: string; retry?: () => void }) {
  return (
    <div role="alert" className="panel flex items-center justify-between gap-3 px-4 py-3">
      <div>
        <State tone="crit">Unavailable: {error}</State>
        <p className="meta mt-1">Check that SQL Server and the API (python -m polarops.api) are running.</p>
      </div>
      {retry && (
        <button className="btn" onClick={retry}>
          <RotateCw size={14} /> Retry
        </button>
      )}
    </div>
  );
}

export function Loading({ rows = 4 }: { rows?: number }) {
  return (
    <div aria-busy="true" aria-label="Loading" className="space-y-2">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton h-9" />
      ))}
    </div>
  );
}

export function Disclosure({ label, children, open }: { label: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <details className="panel" open={open}>
      <summary className="flex items-center gap-2 px-3 py-2 text-[13px] font-medium">
        <ChevronRight size={14} className="chev text-muted" />
        {label}
      </summary>
      <div className="enter border-t border-line p-3">{children}</div>
    </details>
  );
}
