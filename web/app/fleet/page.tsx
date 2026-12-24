"use client";

import { Search } from "lucide-react";
import { useState } from "react";
import { Tolerance } from "@/components/charts";
import { Inspector, temperatureState } from "@/components/inspector";
import { PageHead } from "@/components/shell";
import { Empty, Failure, Loading, Panel } from "@/components/ui";
import { useApi, type Fleet } from "@/lib/api";
import { celsius, percent, stamp, words } from "@/lib/format";

export default function FleetPage() {
  const { data, error, reload } = useApi<Fleet>("/fleet");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<string | null>(null);
  const [lookup, setLookup] = useState("");

  const rows = (data?.shipments ?? []).filter((s) => {
    const text = [s.shipment_id, s.vehicle_id, s.registration, s.cargo_type, s.destination, s.status].join(" ").toLowerCase();
    const kept = filter === "all" || (filter === "breach" && s.temperature === "breach") || (filter === "late" && s.is_late);
    return kept && text.includes(search.trim().toLowerCase());
  });

  return (
    <>
      <PageHead title="Fleet" note={data ? `${rows.length} of ${data.shipments.length} active shipments` : undefined}>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (lookup.trim()) setOpen(lookup.trim().toUpperCase());
          }}
        >
          <input className="input num w-40!" aria-label="Open any shipment by id" placeholder="Open by ID" value={lookup} onChange={(e) => setLookup(e.target.value)} />
        </form>
      </PageHead>
      <div className="page space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="relative min-w-64 flex-1">
            <Search size={14} className="absolute top-2.5 left-2.5 text-muted" />
            <input className="input pl-8!" aria-label="Search shipments" placeholder="Shipment, vehicle, cargo or destination" value={search} onChange={(e) => setSearch(e.target.value)} />
          </label>
          {[["all", "All"], ["breach", "Out of range"], ["late", "Late"]].map(([key, label]) => (
            <button key={key} className={`btn ${filter === key ? "btn-primary" : ""}`} aria-pressed={filter === key} onClick={() => setFilter(key)}>
              {label}
            </button>
          ))}
        </div>
        {error && <Failure error={error} retry={reload} />}
        {!data && !error && <Loading />}
        {data && (
          <Panel className="overflow-x-auto">
            <table className="table">
              <thead>
                <tr>
                  <th>Shipment</th><th>Vehicle</th><th>Cargo</th><th>Status</th>
                  <th className="r">Latest</th><th className="w-40">Against limits</th><th>Compliance</th>
                  <th className="r">Delay risk</th><th className="r">Behind</th><th>Last reading (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.shipment_id} tabIndex={0} onClick={() => setOpen(s.shipment_id)} onKeyDown={(e) => e.key === "Enter" && setOpen(s.shipment_id)}>
                    <td className="num">{s.shipment_id}</td>
                    <td className="num">{s.registration}</td>
                    <td>{s.cargo_type}</td>
                    <td>{words(s.status)}</td>
                    <td className="r num">{celsius(s.temperature_c)}</td>
                    <td><Tolerance shipment={s} /></td>
                    <td>{temperatureState(s.temperature)}</td>
                    <td className="r num">{percent(s.delay_probability)}</td>
                    <td className={`r num ${s.is_late ? "text-warn" : ""}`}>{s.late_minutes} min</td>
                    <td className="num">{s.event_ts ? stamp(s.event_ts).replace(" UTC", "") : "no telemetry"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {rows.length === 0 && <Empty title="No active shipment matches" hint="Delivered and cancelled shipments open by ID." />}
          </Panel>
        )}
      </div>
      <Inspector id={open} onClose={() => setOpen(null)} />
    </>
  );
}
