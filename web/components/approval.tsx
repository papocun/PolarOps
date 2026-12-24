"use client";

import { Check, X } from "lucide-react";
import { useState } from "react";
import { call, sessionId, type Approval } from "@/lib/api";
import { stamp, words } from "@/lib/format";
import { State } from "./ui";

export function reasonOf(approval: Approval): { shipment_id?: string; reason?: string } {
  try {
    return JSON.parse(approval.payload);
  } catch {
    return { reason: approval.payload };
  }
}

/** Success is shown only after the backend confirms it. */
export function Proposal({ approval, onDecided }: {
  approval: Pick<Approval, "approval_id" | "action" | "status"> & { shipment_id?: string; reason?: string; requested_at?: string };
  onDecided: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const status = done || approval.status;

  async function decide(approve: boolean) {
    setBusy(true);
    setError("");
    try {
      const result = await call<{ status: string }>(`/approvals/${approval.approval_id}`, {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId(), approve }),
      });
      setDone(result.status);
      onDecided();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "not decided");
      onDecided();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="border-l-2 border-warn bg-raised px-3 py-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium first-letter:uppercase">
          {words(approval.action)} <span className="num text-muted">{approval.shipment_id}</span>
        </p>
        {status === "pending" ? <State tone="warn">Needs your approval</State> : (
          <span className="enter"><State tone={status === "approved" ? "good" : "muted"}>{words(status)}</State></span>
        )}
      </div>
      {approval.reason && <p className="mt-1 text-[13px]">{approval.reason}</p>}
      {approval.requested_at && <p className="meta mt-1">Requested {stamp(approval.requested_at)}</p>}
      {status === "pending" && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button className="btn btn-primary" disabled={busy} onClick={() => decide(true)}>
            <Check size={14} /> Approve
          </button>
          <button className="btn" disabled={busy} onClick={() => decide(false)}>
            <X size={14} /> Reject
          </button>
          <span className="meta">Approving only records the action. Nothing is sent to drivers or vehicles.</span>
        </div>
      )}
      {error && <p role="alert" className="mt-1"><State tone="crit">{error}</State></p>}
    </div>
  );
}
