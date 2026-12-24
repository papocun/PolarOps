"use client";

import {
  CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import type { Limits, Reading, Shipment } from "@/lib/api";
import { celsius, clock, stamp } from "@/lib/format";

const SERIES = ["var(--color-signal)", "var(--color-info)", "var(--color-good)"];
const AXIS = { fill: "var(--color-muted)", fontSize: 11 };

/** Recorded readings with the permitted band behind them. Times are UTC. */
export function Trace({ readings, limits, height = 240 }: { readings: Reading[]; limits: Limits | null; height?: number }) {
  const probes = [...new Set(readings.map((r) => r.sensor_id))].sort();
  const rows = new Map<number, Record<string, number>>();
  for (const r of readings) {
    const at = Date.parse(r.event_ts);
    rows.set(at, { ...(rows.get(at) ?? { at }), [r.sensor_id]: r.temperature_c });
  }
  const values = readings.map((r) => r.temperature_c);
  const bounds = [limits?.min_c, limits?.max_c].filter((v): v is number => v !== null && v !== undefined);
  const low = Math.floor((Math.min(...values, ...bounds) - 3) / 5) * 5;
  const high = Math.ceil((Math.max(...values, ...bounds) + 3) / 5) * 5;
  return (
    <figure>
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={[...rows.values()].sort((a, b) => a.at - b.at)} margin={{ top: 8, right: 12, bottom: 0, left: -8 }}>
          <CartesianGrid stroke="var(--color-line)" vertical={false} />
          {limits && (
            <ReferenceArea y1={limits.min_c ?? low} y2={limits.max_c ?? high} fill="var(--color-signal)" fillOpacity={0.08} />
          )}
          {bounds.map((bound) => (
            <ReferenceLine key={bound} y={bound} stroke="var(--color-warn)" strokeDasharray="4 4" />
          ))}
          <XAxis dataKey="at" type="number" scale="time" domain={["dataMin", "dataMax"]} tickFormatter={(v) => clock(new Date(v).toISOString())} tick={AXIS} stroke="var(--color-line)" />
          <YAxis domain={[low, high]} tick={AXIS} stroke="var(--color-line)" unit="°" width={44} />
          <Tooltip
            isAnimationActive={false}
            contentStyle={{ background: "var(--color-raised)", border: "1px solid var(--color-line)", borderRadius: 6, fontSize: 12 }}
            labelFormatter={(v) => stamp(new Date(Number(v)).toISOString())}
            formatter={(v, name) => [celsius(Number(v)), String(name)]}
          />
          {probes.map((probe, i) => (
            <Line key={probe} dataKey={probe} stroke={SERIES[i % SERIES.length]} strokeWidth={2} dot={{ r: 3 }} animationDuration={200} connectNulls />
          ))}
        </LineChart>
      </ResponsiveContainer>
      <figcaption className="meta mt-1">
        °C, UTC. {probes.join(", ")}. {limits ? `Shaded: permitted ${limits.allowed}.` : "No rule for this cargo."}
      </figcaption>
    </figure>
  );
}

const FROM = -30;
const TO = 40;
const at = (v: number) => `${((Math.min(Math.max(v, FROM), TO) - FROM) / (TO - FROM)) * 100}%`;

/** One temperature scale for every cargo: the band is what is allowed, the mark is the latest reading. */
export function Tolerance({ shipment }: { shipment: Shipment }) {
  const { limits, temperature_c: value, temperature } = shipment;
  const left = limits?.min_c ?? FROM;
  const right = limits?.max_c ?? TO;
  return (
    <div role="img" aria-label={`Latest ${celsius(value)}, permitted ${limits?.allowed ?? "no rule"}`} className="relative h-4 w-full min-w-24">
      <div className="absolute inset-x-0 top-[7px] h-0.5 bg-line" />
      {limits && (
        <div className="absolute top-1 h-2 rounded-[2px] bg-signal/30" style={{ left: at(left), width: `calc(${at(right)} - ${at(left)})` }} />
      )}
      {value !== null && (
        <div className={`absolute top-0 h-4 w-[3px] -translate-x-1/2 rounded-full ${temperature === "breach" ? "bg-crit" : "bg-text"}`} style={{ left: at(value) }} />
      )}
    </div>
  );
}

/** Recorded positions on a plain latitude/longitude grid. No basemap, so nothing leaves this machine. */
export function Positions({ tracks, height = 220, onPick }: {
  tracks: { id: string; points: Reading[]; alert: boolean }[]; height?: number; onPick?: (id: string) => void;
}) {
  const all = tracks.flatMap((t) => t.points);
  if (!all.length) return <p className="meta">No recorded positions.</p>;
  const lat = [Math.min(...all.map((p) => p.latitude)), Math.max(...all.map((p) => p.latitude))];
  const lon = [Math.min(...all.map((p) => p.longitude)), Math.max(...all.map((p) => p.longitude))];
  // Equal degrees on both axes, so a north-south road looks north-south.
  const span = Math.max(lat[1] - lat[0], lon[1] - lon[0], 0.5) * 1.2;
  const width = 320;
  const x = (v: number) => width / 2 + ((v - (lon[0] + lon[1]) / 2) / span) * (height - 40);
  const y = (v: number) => height / 2 - ((v - (lat[0] + lat[1]) / 2) / span) * (height - 40);
  const marks = [-0.4, 0, 0.4];
  return (
    <figure>
      <svg viewBox={`0 0 ${width} ${height}`} className="mx-auto w-full max-w-[420px]" role="img" aria-label="Recorded shipment positions">
        {marks.map((m) => {
          const gy = (lat[0] + lat[1]) / 2 + m * span;
          const gx = (lon[0] + lon[1]) / 2 + m * span;
          return (
            <g key={m} stroke="var(--color-line)" fill="var(--color-muted)" fontSize="9">
              <line x1="0" x2={width} y1={y(gy)} y2={y(gy)} />
              <line y1="0" y2={height} x1={x(gx)} x2={x(gx)} />
              <text x="2" y={y(gy) - 3} stroke="none">{gy.toFixed(2)}°</text>
              <text x={x(gx) + 3} y={height - 3} stroke="none">{gx.toFixed(2)}°</text>
            </g>
          );
        })}
        {[...tracks].sort((a, b) => Number(a.alert) - Number(b.alert)).map((t, i) => {
          const path = [...t.points].sort((a, b) => a.event_ts.localeCompare(b.event_ts));
          const last = path.at(-1);
          if (!last) return null;
          const colour = t.alert ? "var(--color-crit)" : "var(--color-signal)";
          return (
            <g key={t.id} onClick={() => onPick?.(t.id)} className={onPick ? "cursor-pointer" : ""}>
              <polyline points={path.map((p) => `${x(p.longitude)},${y(p.latitude)}`).join(" ")} fill="none" stroke={colour} strokeWidth="1.5" opacity="0.55" />
              <circle cx={x(last.longitude)} cy={y(last.latitude)} r="4" fill={colour} />
              <text x={x(last.longitude) + (i % 2 ? -8 : 8)} y={y(last.latitude) - 6} textAnchor={i % 2 ? "end" : "start"} fontSize="10" fill="var(--color-text)">{t.id}</text>
              <title>{`${t.id}, last ${stamp(last.event_ts)}`}</title>
            </g>
          );
        })}
      </svg>
      <figcaption className="meta">Recorded positions, latitude and longitude. No basemap.</figcaption>
    </figure>
  );
}
