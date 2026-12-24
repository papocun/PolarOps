"use client";

import { Activity, BookOpen, ClipboardList, LayoutList, MessagesSquare, PanelLeft, Settings, TriangleAlert, Truck } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useApi, type Status } from "@/lib/api";
import { State } from "./ui";

const PAGES = [
  ["/", "Overview", Activity],
  ["/fleet", "Fleet", Truck],
  ["/incidents", "Incidents", TriangleAlert],
  ["/dispatch", "Dispatch", MessagesSquare],
  ["/knowledge", "Knowledge", BookOpen],
  ["/audit", "Audit", ClipboardList],
] as const;

const StatusContext = createContext<Status | null>(null);
export const useStatus = () => useContext(StatusContext);

/** Two limit lines and a reading that passes through them. */
function Mark() {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true" fill="none">
      <path d="M1 5.5h20M1 16.5h20" stroke="var(--color-muted)" strokeWidth="1.5" />
      <path d="M1.5 13 6 11l4 2 4.5-11L17 11h4" stroke="var(--color-signal)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { data: status, error } = useApi<Status>("/status");
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => setCollapsed(localStorage.getItem("polarops.collapsed") === "1"), []);
  const toggle = () => {
    localStorage.setItem("polarops.collapsed", collapsed ? "0" : "1");
    setCollapsed(!collapsed);
  };
  const link = (href: string, label: string, Icon: typeof LayoutList) => (
    <Link key={href} href={href} className="nav" aria-current={path === href ? "page" : undefined} title={label} aria-label={label}>
      <Icon size={16} strokeWidth={1.75} />
      <span className="side-text">{label}</span>
    </Link>
  );
  return (
    <StatusContext.Provider value={status}>
      <div className="shell" data-collapsed={collapsed}>
        <aside className="side">
          <div className="brand">
            <Mark />
            <span className="side-text">PolarOps</span>
          </div>
          <nav aria-label="Main" className="flex flex-col gap-0.5">
            {PAGES.map(([href, label, Icon]) => link(href, label, Icon))}
          </nav>
          <div className="mt-auto space-y-2">
            <div className="side-text space-y-1 px-2.5 pb-1">
              {error ? (
                <State tone="crit">API unreachable</State>
              ) : status ? (
                <>
                  <State tone={status.offline ? "warn" : "info"}>{status.offline ? "Offline demo" : "Gemini configured"}</State>
                  <br />
                  <State tone={status.search_problem ? "crit" : "info"}>
                    {status.search_problem ? "Policy search off" : `Index: ${status.vector_store}`}
                  </State>
                </>
              ) : (
                <State tone="muted">Connecting</State>
              )}
            </div>
            {link("/settings", "Settings", Settings)}
            <button className="nav w-full" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
              <PanelLeft size={16} strokeWidth={1.75} />
              <span className="side-text">Collapse</span>
            </button>
          </div>
        </aside>
        <main className="min-w-0">{children}</main>
      </div>
    </StatusContext.Provider>
  );
}

export function PageHead({ title, note, children }: { title: string; note?: ReactNode; children?: ReactNode }) {
  return (
    <header className="topbar">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3">
        <h1>{title}</h1>
        {note && <span className="meta">{note}</span>}
      </div>
      <div className="flex items-center gap-2">{children}</div>
    </header>
  );
}
