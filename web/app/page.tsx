"use client";

import { ArrowRight, RotateCw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Positions, Tolerance, Trace } from "@/components/charts";
import { Inspector, temperatureState } from "@/components/inspector";
import { PageHead, useStatus } from "@/components/shell";
import { Empty, Failure, Loading, Panel, State } from "@/components/ui";
import { useApi, type Fleet, type Shipment } from "@/lib/api";
import { age, celsius, percent, stamp } from "@/lib/format";

export default function Overview() {
  const { data, error, loading, reload } = useApi<Fleet>("/fleet");
  const status = useStatus();
  const [open, setOpen] = useState<string | null>(null);

  const ships = data?.shipments ?? [];
  const incidents = data?.incidents ?? [];
  const flagged = new Set(incidents.map((i) => i.shipment_id));
  const atRisk = ships
    .filter((s) => flagged.has(s.shipment_id) || s.temperature !== "in_range" || s.is_late)
    .sort((a, b) => rank(b, flagged) - rank(a, flagged));
  const judged = ships.filter((s) => s.readings_in_range !== null);
  const total = judged.reduce((n, s) => n + s.readings, 0);
  const inside = judged.reduce((n, s) => n + (s.readings_in_range ?? 0), 0);
  const newest = ships.map((s) => s.event_ts).filter(Boolean).sort().at(-1) ?? null;
  const focus = atRisk[0] ?? ships[0];
  const origin = [...new Set(ships.map((s) => s.data_origin))].join(", ");

  return (
    <>
      <PageHead title="Operations" note={newest ? `Newest reading ${stamp(newest)}, ${age(newest)}. Data origin: ${origin}. Not a live feed.` : undefined}>
        <button className="btn" onClick={reload} disabled={loading}>
          <RotateCw size={14} /> Refresh
        </button>
      </PageHead>
      <div className="page space-y-5">
        {error && <Failure error={error} retry={reload} />}
        {!data && !error && <Loading rows={6} />}
        {data && (
          <>
            <div className="strip">
              <Figure label="Active shipments" value={ships.length} note="in transit or delayed" />
              <Figure label="Open incidents" value={incidents.length} note="from deterministic rules" tone={incidents.length ? "text-crit" : ""} />
              <Figure label="Readings in range" value={total ? percent(inside / total) : "n/a"} note={`${inside} of ${total} readings`} />
              <Figure label="Shipments at risk" value={atRisk.length} note="incident, breach, unknown or late" tone={atRisk.length ? "text-warn" : ""} />
            </div>

            <div className="grid gap-4 xl:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]">
              <div className="space-y-4">
                {focus && (
                  <Panel
                    title={`${atRisk.length ? "Look here first" : "Latest shipment"}: ${focus.shipment_id}`}
                    aside={
                      <button className="btn" onClick={() => setOpen(focus.shipment_id)}>
                        Open shipment <ArrowRight size={14} />
                      </button>
                    }
                  >
                    <div className="panel-body space-y-3">
                      <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
                        <span className={`num text-[32px] leading-none ${focus.temperature === "breach" ? "text-crit" : ""}`}>{celsius(focus.temperature_c)}</span>
                        {temperatureState(focus.temperature)}
                        <span className="meta">
                          Permitted {focus.limits?.allowed ?? "no rule"}. {focus.cargo_type}, {focus.origin} to {focus.destination}. {stamp(focus.event_ts)}
                        </span>
                      </div>
                      {focus.history.length ? <Trace readings={focus.history} limits={focus.limits} height={220} /> : <Empty title="No telemetry" hint="The temperature is unknown, not normal." />}
                    </div>
                  </Panel>
                )}
                <Panel title="Fleet against its limits" aside="Scale -30 to 40 °C">
                  {ships.length === 0 && <Empty title="No active shipments" />}
                  {ships.map((s) => (
                    <button key={s.shipment_id} className="row grid! grid-cols-[88px_minmax(0,1fr)_86px] items-center gap-4" onClick={() => setOpen(s.shipment_id)}>
                      <span className="num">{s.shipment_id}</span>
                      <Tolerance shipment={s} />
                      <span className="num text-right text-[13px]">{celsius(s.temperature_c)}</span>
                    </button>
                  ))}
                </Panel>
              </div>

              <div className="space-y-4">
                <Panel title="Needs attention" aside={<Link href="/incidents">All incidents</Link>}>
                  {atRisk.length === 0 && <Empty title="Nothing needs attention" hint="On the recorded data." />}
                  {atRisk.map((s) => (
                    <button key={s.shipment_id} className="row" onClick={() => setOpen(s.shipment_id)}>
                      <span className="flex justify-between gap-2">
                        <span className="num">{s.shipment_id}</span>
                        {flagged.has(s.shipment_id) ? <State tone="crit">Open incident</State> : s.temperature !== "in_range" ? temperatureState(s.temperature) : <State tone="warn">Late</State>}
                      </span>
                      <span className="meta mt-0.5 block">{reason(s, status?.delay_minutes)}</span>
                    </button>
                  ))}
                </Panel>
                <Panel title="Incident timeline">
                  {incidents.length === 0 && <Empty title="No open incident" />}
                  <ol className="panel-body space-y-3">
                    {incidents.map((i) => (
                      <li key={i.incident_id} className="border-l border-crit pl-3">
                        <p className="num text-[13px]">{stamp(i.opened_at)}</p>
                        <p>
                          {i.shipment_id}, {i.excursion ? `${i.excursion.beyond_c} °C beyond ${i.limits?.allowed} for ${i.excursion.minutes} min` : i.rule_id}
                        </p>
                      </li>
                    ))}
                  </ol>
                </Panel>
                <Panel title="Positions">
                  <div className="panel-body">
                    <Positions tracks={ships.map((s) => ({ id: s.shipment_id, points: s.history, alert: flagged.has(s.shipment_id) }))} onPick={setOpen} />
                  </div>
                </Panel>
              </div>
            </div>
          </>
        )}
      </div>
      <Inspector id={open} onClose={() => setOpen(null)} />
    </>
  );
}

function rank(s: Shipment, flagged: Set<string>) {
  return (flagged.has(s.shipment_id) ? 8 : 0) + (s.temperature === "breach" ? 4 : s.temperature === "unknown" ? 2 : 0) + (s.is_late ? 1 : 0);
}

function reason(s: Shipment, limit?: number) {
  const parts = [];
  if (s.temperature === "breach") parts.push(`${celsius(s.temperature_c)}, permitted ${s.limits?.allowed}`);
  if (s.temperature === "unknown") parts.push("temperature unknown");
  if (s.is_late) parts.push(`${s.late_minutes} min behind plan${limit ? `, limit ${limit}` : ""}`);
  return parts.join(". ") || `${s.cargo_type} to ${s.destination}`;
}

function Figure({ label, value, note, tone = "" }: { label: string; value: string | number; note: string; tone?: string }) {
  return (
    <div>
      <p className="meta">{label}</p>
      <p className={`v num ${tone}`}>{value}</p>
      <p className="meta">{note}</p>
    </div>
  );
}
