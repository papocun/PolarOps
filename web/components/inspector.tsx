"use client";

import { X } from "lucide-react";
import { Dialog, VisuallyHidden } from "radix-ui";
import { useState } from "react";
import { useApi, type ShipmentDetail } from "@/lib/api";
import { celsius, percent, stamp, words } from "@/lib/format";
import { Positions, Trace } from "./charts";
import { Failure, Loading, State } from "./ui";

export function temperatureState(value: "in_range" | "breach" | "unknown") {
  return value === "breach" ? (
    <State tone="crit">Out of range</State>
  ) : value === "in_range" ? (
    <State tone="good">In range</State>
  ) : (
    <State tone="muted">Unknown</State>
  );
}

function Body({ id }: { id: string }) {
  const { data: s, error, reload } = useApi<ShipmentDetail>(`/shipments/${encodeURIComponent(id)}`);
  if (error) return <div className="p-4"><Failure error={error} retry={reload} /></div>;
  if (!s) return <div className="p-4"><Loading rows={6} /></div>;
  const facts: [string, string][] = [
    ["Vehicle", `${s.registration} (${s.vehicle_id})`],
    ["Route", `${s.origin} to ${s.destination}`],
    ["Planned arrival", stamp(s.planned_eta)],
    ["Current estimate", stamp(s.current_eta)],
    ["Behind plan", `${s.late_minutes} min`],
    ["Delay probability", percent(s.delay_probability)],
    ["Latest reading", `${celsius(s.temperature_c)}, ${stamp(s.event_ts)}`],
    ["Data origin", s.data_origin],
  ];
  return (
    <div className="enter space-y-5 p-5">
      <div className="flex flex-wrap items-center gap-4">
        {temperatureState(s.temperature)}
        <State tone="info">{words(s.status)}</State>
        {s.is_late && <State tone="warn">Late</State>}
        <span className="meta">{s.cargo_type}</span>
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt className="meta">{label}</dt>
            <dd className="num text-[13px]">{value}</dd>
          </div>
        ))}
      </dl>
      <section>
        <h3 className="mb-2 text-[13px] font-semibold">Temperature history</h3>
        {s.history.length ? <Trace readings={s.history} limits={s.limits} /> : <p className="meta">No telemetry: the temperature is unknown, not normal.</p>}
      </section>
      <section>
        <h3 className="mb-2 text-[13px] font-semibold">Cargo requirement</h3>
        {s.limits ? (
          <>
            <p>{s.limits.quote}</p>
            <p className="meta mt-1">{s.limits.policy}. Recorded as an incident after more than {s.limits.record_after_minutes} min.</p>
          </>
        ) : (
          <p className="meta">No temperature rule exists for this cargo.</p>
        )}
      </section>
      <section>
        <h3 className="mb-2 text-[13px] font-semibold">Excursions in recorded telemetry</h3>
        {s.excursions.length === 0 && <p className="meta">None recorded.</p>}
        {s.excursions.map((e) => (
          <div key={e.started_at + e.sensor_id} className="flex flex-wrap justify-between gap-2 border-t border-line py-2">
            <span className="num text-[13px]">{stamp(e.started_at)}</span>
            <span className="num text-[13px]">{e.min_c} to {e.max_c} °C, {e.minutes} min</span>
            <State tone={e.open ? "crit" : "muted"}>{e.open ? "Still open" : "Ended"}</State>
          </div>
        ))}
      </section>
      {s.history.length > 0 && <Positions tracks={[{ id: s.shipment_id, points: s.history, alert: s.temperature === "breach" }]} />}
    </div>
  );
}

export function Inspector({ id, onClose }: { id: string | null; onClose: () => void }) {
  // Keeps the content in place while the drawer slides out.
  const [shown, setShown] = useState(id);
  if (id && id !== shown) setShown(id);
  return (
    <Dialog.Root open={Boolean(id)} onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="scrim" />
        <Dialog.Content className="drawer">
          <div className="panel-head sticky top-0 z-10 bg-surface">
            <Dialog.Title className="num text-[15px] font-semibold">{shown}</Dialog.Title>
            <VisuallyHidden.Root>
              <Dialog.Description>Shipment detail</Dialog.Description>
            </VisuallyHidden.Root>
            <Dialog.Close className="btn" aria-label="Close">
              <X size={14} />
            </Dialog.Close>
          </div>
          {shown && <Body id={shown} />}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
