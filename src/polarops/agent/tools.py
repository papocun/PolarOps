"""The only things the model can ask for. Code validates arguments and runs them."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from polarops import rules as rule_engine
from polarops.approvals import ACTIONS, Approvals
from polarops.fleet import FleetQueries, QueryFailed, QueryRejected
from polarops.retrieval import Retriever
from polarops.weather import ATTRIBUTION, Weather

TOOLS = (
    "shipment",
    "active_fleet",
    "open_incidents",
    "search_policy",
    "weather",
    "propose_action",
)
READINGS_SHOWN = 8


@dataclass
class Context:
    """What one request has collected. Every item has an id the answer must cite."""

    session_id: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    approvals: list[dict[str, str]] = field(default_factory=list)
    shipments: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add(self, prefix: str, kind: str, text: str, **extra: Any) -> str:
        number = 1 + sum(item["id"].startswith(prefix) for item in self.evidence)
        identifier = f"{prefix}{number}"
        self.evidence.append({"id": identifier, "kind": kind, "text": text, **extra})
        return identifier


class Toolbox:
    def __init__(
        self,
        fleet: FleetQueries,
        retriever: Retriever | None,
        weather: Weather,
        rules: rule_engine.RuleSet,
        policy_reader: Any,
        approvals: Approvals,
    ) -> None:
        self._fleet = fleet
        self._retriever = retriever
        self._sky = weather
        self._rules = rules
        self._reader = policy_reader
        self._approvals = approvals

    def run(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        """A short result for the model and the audit. Failures become stated gaps."""
        name = call.get("tool", "")
        if name not in TOOLS:
            return {"error": "unknown tool"}
        try:
            result: dict[str, Any] = getattr(self, f"_{name}")(call, context)
        except (QueryRejected, QueryFailed, ValueError) as error:
            result = {"error": str(error)[:200]}
        except Exception as error:  # one tool failing must not invent or lose evidence
            result = {"error": type(error).__name__}
        if "error" in result:
            context.gaps.append(f"{name} failed: {result['error']}")
        return result

    def _shipment(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        shipment_id = call.get("shipment_id", "").strip().upper()
        found = self._fleet.run("shipment_state", {"shipment_id": shipment_id}).rows
        if not found:
            context.gaps.append(f"shipment {shipment_id} was not found")
            return {"found": False}
        state = found[0]
        readings = self._fleet.run(
            "telemetry_history", {"shipment_id": shipment_id, "limit": 500}
        ).rows
        context.shipments[shipment_id] = state
        ids = [
            context.add(
                "S",
                "shipment",
                f"{shipment_id}: {state['status']}, {state['cargo_type']}, "
                f"{state['origin']} to {state['destination']}, planned ETA {state['planned_eta']}, "
                f"current ETA {state['current_eta']}; data origin: {state['data_origin']}",
            )
        ]
        for row in readings[:READINGS_SHOWN]:
            ids.append(
                context.add(
                    "R",
                    "reading",
                    f"{shipment_id} probe {row['sensor_id']} at {row['event_ts']}: "
                    f"{row['temperature_c']} °C (row {row['event_id']}, {row['data_origin']})",
                )
            )
        if not readings:
            context.gaps.append(f"{shipment_id} has no telemetry")
        latest = readings[0]["event_ts"] if readings else state["source_updated_at"]
        policy = rule_engine.policy_in_force(self._reader, rule_engine.when(latest).date())
        findings = rule_engine.evaluate(state, readings, self._rules, policy)
        for finding in findings:
            identifier = context.add("F", "finding", finding.detail, rule=finding.rule_id)
            context.findings.append({"id": identifier, **finding.as_dict()})
            ids.append(identifier)
        return {"found": True, "evidence_ids": ids}

    def _active_fleet(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        result = self._fleet.run("active_fleet", {"limit": 50})
        ids = [
            context.add(
                "A",
                "fleet",
                f"{r['shipment_id']}: {r['status']}, {r['cargo_type']}, latest "
                f"{r['temperature_c']} °C at {r['event_ts']}; {r['data_origin']}",
            )
            for r in result.rows
        ]
        return {"rows": len(ids), "evidence_ids": ids, "truncated": result.truncated}

    def _open_incidents(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        result = self._fleet.run("open_incidents", {"limit": 50})
        ids = [
            context.add(
                "I",
                "incident",
                f"incident {r['incident_id']} on {r['shipment_id']}: {r['rule_id']} "
                f"({r['severity']}) on probe {r['sensor_id']} since {r['opened_at']}",
            )
            for r in result.rows
        ]
        if not ids:
            context.gaps.append("no open incident is recorded; detection may not have run")
        return {"rows": len(ids), "evidence_ids": ids}

    def _search_policy(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        if self._retriever is None:
            return {"error": "policy search is not available"}
        query = call.get("query", "").strip()[:500]
        if not query:
            return {"error": "no query"}
        # The cargo type and date come from the shipment's records, never from the model.
        state = next(iter(context.shipments.values()), None)
        cargo = state["cargo_type_id"] if state else None
        as_of = datetime.now(UTC).date()
        if state and state.get("event_ts"):
            as_of = rule_engine.when(state["event_ts"]).date()
        if cargo not in (None, "CT-CHILLED", "CT-FROZEN"):
            cargo = None
        found = self._retriever.retrieve(query, as_of, cargo_type=cargo)
        if found.status == "unavailable":
            return {"error": f"policy search unavailable: {found.detail}"}
        if found.status == "insufficient_evidence":
            context.gaps.append("no policy passage is relevant enough to the question")
        if found.status == "ambiguous":
            context.gaps.append("the rule differs by cargo type and none was named")
        ids = [
            context.add("P", "policy", p.text, citation=p.citation, chunk=p.chunk_id, doc=p.doc_id)
            for p in found.passages
        ]
        return {"status": found.status, "evidence_ids": ids}

    def _weather(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        shipment_id = call.get("shipment_id", "").strip().upper()
        state = context.shipments.get(shipment_id)
        if not state or state.get("latitude") is None:
            return {"error": "no known position; look up the shipment first"}
        result = self._sky.current(float(state["latitude"]), float(state["longitude"]))
        if result.status == "unavailable":
            context.gaps.append(f"weather unavailable: {result.reason}")
            return {"status": "unavailable"}
        identifier = context.add(
            "W",
            "weather",
            f"{result.label}: {result.temperature_c} °C, humidity {result.humidity_percent}%, "
            f"precipitation {result.precipitation_mm} mm, wind {result.wind_speed_kmh} km/h "
            f"near {shipment_id}'s last position, observed {result.observed_at}, "
            f"status {result.status}, age {result.age_seconds} s. {ATTRIBUTION}",
        )
        return {"status": result.status, "evidence_ids": [identifier]}

    def _propose_action(self, call: dict[str, str], context: Context) -> dict[str, Any]:
        action = call.get("action", "")
        shipment_id = call.get("shipment_id", "").strip().upper()
        if action not in ACTIONS:
            return {"error": f"action must be one of {', '.join(ACTIONS)}"}
        if shipment_id not in context.shipments:
            return {"error": "look up the shipment before proposing an action on it"}
        if context.approvals:
            return {"error": "one proposal per request"}
        payload = {"shipment_id": shipment_id, "reason": call.get("reason", "")[:300]}
        approval_id = self._approvals.request(context.session_id, action, payload)
        context.approvals.append({"approval_id": approval_id, "action": action, **payload})
        return {"status": "pending approval", "approval_id": approval_id}


def for_model(context: Context) -> str:
    """Evidence as JSON, so document text stays quoted data."""
    return json.dumps(
        [{"id": e["id"], "kind": e["kind"], "text": e["text"][:800]} for e in context.evidence],
        ensure_ascii=False,
    )
