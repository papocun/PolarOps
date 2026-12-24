"use client";

import { useCallback, useEffect, useState } from "react";

export type Limits = {
  id: string; min_c: number | null; max_c: number | null; allowed: string;
  record_after_minutes: number; policy: string; quote: string;
};
export type Reading = {
  event_id: number; shipment_id: string; sensor_id: string; event_ts: string; ingested_at: string;
  temperature_c: number; latitude: number; longitude: number; delay_probability: number | null;
  source_system: string; data_origin: string;
};
export type Shipment = {
  shipment_id: string; status: string; origin: string; destination: string; planned_eta: string | null;
  current_eta: string | null; vehicle_id: string; registration: string; cargo_type: string;
  data_origin: string; event_ts: string | null; temperature_c: number | null;
  delay_probability: number | null; temperature: "in_range" | "breach" | "unknown";
  limits: Limits | null; late_minutes: number; is_late: boolean; readings: number;
  readings_in_range: number | null; history: Reading[];
};
export type Excursion = {
  sensor_id: string; started_at: string; last_at: string; readings: number; minutes: number;
  min_c: number; max_c: number; beyond_c: number; open: boolean;
};
export type Incident = {
  incident_id: number; shipment_id: string; sensor_id: string; rule_id: string; rule_version: number;
  severity: "incident" | "excursion"; opened_at: string; policy_unverified: boolean | number;
  data_origin: string; cargo_type?: string; registration?: string; origin?: string;
  destination?: string; limits?: Limits | null; excursion?: Excursion | null;
};
export type Fleet = { shipments: Shipment[]; incidents: Incident[]; generated_at: string };
export type ShipmentDetail = Shipment & { excursions: Excursion[]; incidents: Incident[] };
export type Approval = {
  approval_id: string; session_id: string; action: string; payload: string;
  status: "pending" | "approved" | "rejected"; requested_at: string; decided_at: string | null;
};
export type IncidentQueue = { incidents: Incident[]; response_policy: string; approvals: Approval[] };
export type Evidence = { id: string; kind: string; text: string; citation?: string; doc?: string };
export type Finding = {
  id: string; rule_id: string; rule_version: number; kind: string; detail: string; doc_id: string;
  policy_verified: boolean;
};
export type Answer = {
  status: string; summary: string; model: string; missing: string[]; cited: string[];
  recommendations: { text: string; evidence: string[] }[];
  evidence: Evidence[]; findings: Finding[];
  approvals: { approval_id: string; action: string; shipment_id: string; reason?: string }[];
  trace: { tool: string; args: Record<string, string>; result: unknown }[];
};
export type AuditEvent = {
  audit_id: string; type: string; tool: string | null; input: unknown; output: unknown; at: string;
};
export type AuditRequest = {
  request_id: string; session_id: string; at: string; title: string;
  state: "ok" | "unverified" | "error" | "incomplete"; tools: string[]; events: AuditEvent[];
};
export type Doc = {
  doc_id: string; title: string; format: string; version: string; revision: number;
  effective_from: string; synthetic: boolean; indexed_at: string | null;
  passages: { chunk_id: string; section: string[] | null; text: string; page: number | null; row_from: number | null; row_to: number | null }[];
};
export type Knowledge = { documents: Doc[]; not_indexed: string[] };
export type SyncReport = {
  published: string[]; pending: string[]; withdrawn: string[]; unchanged: number;
  embedded: number; upserted: number; removed: number; errors: string[];
};
export type Status = {
  provider: string; offline: boolean; live_calls: boolean; gemini_key_set: boolean;
  vector_store: string; search_problem: string; weather_attribution: string;
  usage: { requests: number; input_tokens: number; output_tokens: number } | null;
  rules: Limits[]; delay_minutes: number;
};

/** Never retried automatically: a question costs quota and a decision happens once. */
export async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "x-polarops": "1" };
  if (typeof init.body === "string") headers["content-type"] = "application/json";
  const response = await fetch(`/api${path}`, { ...init, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : `HTTP ${response.status}`;
    // A 503 carries only an error type; say what the operator can check.
    throw new Error(response.status === 503 ? `A local service is unavailable (${detail}). Check that SQL Server and the API are running.` : detail);
  }
  return response.json() as Promise<T>;
}

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(Boolean(path));
  const reload = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    try {
      setData(await call<T>(path));
      setError("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "request failed");
    } finally {
      setLoading(false);
    }
  }, [path]);
  useEffect(() => {
    setData(null);
    void reload();
  }, [reload]);
  return { data, error, loading, reload };
}

export function sessionId(fresh = false): string {
  let id = fresh ? null : sessionStorage.getItem("polarops.session");
  if (!id) {
    const bytes = crypto.getRandomValues(new Uint8Array(6));
    id = `web-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
    sessionStorage.setItem("polarops.session", id);
  }
  return id;
}
