"use client";

import { PageHead, useStatus } from "@/components/shell";
import { Loading, Panel, State } from "@/components/ui";

export default function SettingsPage() {
  const s = useStatus();
  if (!s) return (<><PageHead title="Settings" /><div className="page"><Loading /></div></>);
  const facts: [string, string, boolean][] = [
    ["Assistant", s.offline ? "Offline demo, no model" : `${s.provider}, configured`, !s.offline],
    ["Live calls", s.live_calls ? "Enabled" : "Disabled", s.live_calls],
    ["Gemini key", s.gemini_key_set ? "Set in .env" : "Not set", s.gemini_key_set],
    ["Policy search", s.search_problem || `Ready, ${s.vector_store} index`, !s.search_problem],
    ["Model requests since start", String(s.usage?.requests ?? 0), true],
  ];
  return (
    <>
      <PageHead title="Settings" note="Read from the local .env and rule file. Secrets are never sent to the browser." />
      <div className="page max-w-3xl! space-y-4">
        <Panel title="Connections" aside="Configuration, not a reachability test">
          <table className="table">
            <tbody>
              {facts.map(([label, value, good]) => (
                <tr key={label}><td className="text-muted">{label}</td><td><State tone={good ? "info" : "warn"}>{value}</State></td></tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title="Rules in force" className="overflow-x-auto">
          <table className="table">
            <thead><tr><th>Rule</th><th>Permitted</th><th className="r">Incident after</th><th>Policy</th></tr></thead>
            <tbody>
              {s.rules.map((r) => (
                <tr key={r.id}><td className="num">{r.id}</td><td className="num">{r.allowed}</td><td className="r num">{r.record_after_minutes} min</td><td className="num">{r.policy}</td></tr>
              ))}
              <tr><td className="num">late-arrival</td><td className="num">up to {s.delay_minutes} min behind plan</td><td /><td /></tr>
            </tbody>
          </table>
        </Panel>
        <p className="meta">{s.weather_attribution}</p>
      </div>
    </>
  );
}
