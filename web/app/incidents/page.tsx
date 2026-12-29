"use client";

import { Radar } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Proposal, reasonOf } from "@/components/approval";
import { Trace } from "@/components/charts";
import { PageHead } from "@/components/shell";
import { Disclosure, Empty, Failure, Loading, Panel, State } from "@/components/ui";
import { call, useApi, type Incident, type IncidentQueue, type ShipmentDetail } from "@/lib/api";
import { stamp } from "@/lib/format";

export default function Incidents() {
  const { data, error, reload } = useApi<IncidentQueue>("/incidents");
  const [picked, setPicked] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const [running, setRunning] = useState(false);
  const selected = data?.incidents.find((i) => i.incident_id === picked) ?? data?.incidents[0];

  async function detect() {
    setRunning(true);
    try {
      const r = await call<{ evaluated: number; opened: number; closed: number }>("/incidents/detect", { method: "POST" });
      setNotice(`Evaluated ${r.evaluated} readings: ${r.opened} opened, ${r.closed} closed.`);
      await reload();
    } catch (failure) {
      setNotice(`Detection failed: ${failure instanceof Error ? failure.message : "error"}`);
    } finally {
      setRunning(false);
    }
  }

  // The open incident shows its own shipment's decisions, so they are not repeated below.
  const decided = data?.approvals.filter((a) => a.status !== "pending" && reasonOf(a).shipment_id !== selected?.shipment_id) ?? [];

  return (
    <>
      <PageHead title="Incidents" note="An incident closes when a later reading is back in range. There is no manual resolve.">
        <button className="btn" onClick={detect} disabled={running}>
          <Radar size={14} /> {running ? "Detecting" : "Run detection"}
        </button>
      </PageHead>
      <div className="page space-y-3">
        {notice && <p role="status" className="enter meta">{notice}</p>}
        {error && <Failure error={error} retry={reload} />}
        {!data && !error && <Loading />}
        {data && (
          <div className="grid items-start gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
            <Panel title="Queue" aside={`${data.incidents.length} open`}>
              {data.incidents.length === 0 && <Empty title="No open incident" hint="Run detection after new telemetry." />}
              <div role="listbox" aria-label="Open incidents">
                {data.incidents.map((i) => (
                  <button key={i.incident_id} role="option" aria-selected={selected?.incident_id === i.incident_id} className="row" onClick={() => setPicked(i.incident_id)}>
                    <span className="flex justify-between gap-2">
                      <span className="num">{i.shipment_id}</span>
                      <Severity incident={i} />
                    </span>
                    <span className="meta mt-0.5 block">
                      {i.excursion ? `${i.excursion.beyond_c} °C beyond limit, ${i.excursion.minutes} min` : i.rule_id}
                    </span>
                    <span className="meta num block">{stamp(i.opened_at)}</span>
                  </button>
                ))}
              </div>
            </Panel>
            {selected ? (
              <Detail key={selected.incident_id} incident={selected} queue={data} onDecided={reload} />
            ) : (
              <Panel><Empty title="Nothing to triage" /></Panel>
            )}
          </div>
        )}
        {decided.length > 0 && (
          <Disclosure label={`Decisions recorded (${decided.length})`}>
            <div className="space-y-2">
              {decided.map((a) => (
                <Proposal key={a.approval_id} approval={{ ...a, ...reasonOf(a) }} onDecided={reload} />
              ))}
            </div>
          </Disclosure>
        )}
      </div>
    </>
  );
}

function Severity({ incident }: { incident: Incident }) {
  return incident.severity === "incident" ? <State tone="crit">Incident</State> : <State tone="warn">Excursion</State>;
}

function Detail({ incident: i, queue, onDecided }: { incident: Incident; queue: IncidentQueue; onDecided: () => void }) {
  const { data: shipment } = useApi<ShipmentDetail>(`/shipments/${i.shipment_id}`);
  const e = i.excursion;
  const actions = queue.approvals.filter((a) => reasonOf(a).shipment_id === i.shipment_id);
  const facts: [string, string][] = [
    ["Observed", e ? `${e.min_c} to ${e.max_c} °C` : "not available"],
    ["Permitted", i.limits?.allowed ?? "no rule"],
    ["Beyond limit", e ? `${e.beyond_c} °C` : "not available"],
    ["Duration", e ? `${e.minutes} min, ${e.readings} readings` : "not available"],
    ["Opened", stamp(i.opened_at)],
    ["Resolution", "Open"],
  ];
  return (
    <div className="enter space-y-4">
      <Panel title={`${i.shipment_id}, probe ${i.sensor_id}`} aside={<Severity incident={i} />}>
        <div className="panel-body space-y-4">
          <p className="meta">
            {i.cargo_type}, vehicle {i.registration}, {i.origin} to {i.destination}. {i.data_origin} data.
          </p>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {facts.map(([label, value]) => (
              <div key={label}>
                <dt className="meta">{label}</dt>
                <dd className="num">{value}</dd>
              </div>
            ))}
          </dl>
          {shipment && <Trace readings={shipment.history} limits={shipment.limits} height={200} />}
        </div>
      </Panel>
      <Panel title="Shift handover" aside={`Incident #${i.incident_id}`}>
        <div className="panel-body space-y-2">
          <p>{i.shipment_id}, probe {i.sensor_id}. {e
            ? `Recorded ${e.min_c} to ${e.max_c} °C across ${e.readings} readings over ${e.minutes} minutes.`
            : "The matching excursion readings are unavailable."} [Incident #{i.incident_id}]</p>
          <p>{i.limits?.allowed ?? "Limit unavailable"} [{i.rule_id} v{i.rule_version}].
            {Boolean(i.policy_unverified) && " Policy citation unverified."}</p>
          <p>{queue.response_policy
            ? `Next shift: ${queue.response_policy} [breach-response.pdf]`
            : "The response policy is unavailable. Confirm the next step with the shift lead."}</p>
          <Link className="text-signal underline" href={`/dispatch?q=${encodeURIComponent(
            `Draft a cited shift handover for ${i.shipment_id}, incident #${i.incident_id}, probe ${i.sensor_id}, opened ${i.opened_at}. Include the recorded temperature, duration, ${i.rule_id} and the next step supported by the response policy. Flag missing evidence.`
          )}`}>Draft handover in Dispatch</Link>
        </div>
      </Panel>
      <Panel title="Compliance rule" aside={`${i.rule_id} v${i.rule_version}`}>
        <div className="panel-body space-y-2">
          <p>{i.limits?.quote}</p>
          {Boolean(i.policy_unverified) && <State tone="warn">The quoted policy could not be verified</State>}
          <p className="meta">{i.limits?.policy}</p>
        </div>
      </Panel>
      <Panel title="Response required by policy" aside="breach-response.pdf, version in force">
        <p className="panel-body doc">{queue.response_policy || "The breach response document is not indexed."}</p>
      </Panel>
      <Panel title="Proposed actions">
        <div className="panel-body space-y-2">
          {actions.map((a) => (
            <Proposal key={a.approval_id} approval={{ ...a, ...reasonOf(a) }} onDecided={onDecided} />
          ))}
          {!actions.some((a) => a.status === "pending") && (
            <p className="meta">
              No action is waiting. <Link href={`/dispatch?q=${encodeURIComponent(`What should we do about ${i.shipment_id}?`)}`} className="text-signal underline">Ask Dispatch about {i.shipment_id}</Link>
            </p>
          )}
        </div>
      </Panel>
    </div>
  );
}
