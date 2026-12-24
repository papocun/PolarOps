"""Read models for the web app. Derived only from reader queries and the deterministic rules."""

import json
import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text

from polarops import rules as rule_engine
from polarops.agent import Services
from polarops.db import json_row

Row = dict[str, Any]


def query(app: Services, name: str, **params: Any) -> list[Row]:
    return app.fleet.run(name, params).rows


def history(app: Services, shipment_id: str) -> list[Row]:
    """Oldest first."""
    rows = query(app, "telemetry_history", shipment_id=shipment_id, limit=500)
    return sorted(rows, key=lambda r: r["event_ts"])


def late_minutes(state: Mapping[str, Any]) -> int:
    if not (state.get("planned_eta") and state.get("current_eta")):
        return 0
    late = rule_engine.when(state["current_eta"]) - rule_engine.when(state["planned_eta"])
    return max(int(late.total_seconds() // 60), 0)


def limits(rule: rule_engine.TemperatureRule | None) -> Row | None:
    if rule is None:
        return None
    return {
        "id": rule.id,
        "min_c": rule.min_c,
        "max_c": rule.max_c,
        "allowed": rule.allowed,
        "record_after_minutes": rule.record_after_minutes,
        "policy": rule.doc_id,
        "quote": rule.quote,
    }


def excursions(readings: list[Row], rule: rule_engine.TemperatureRule | None) -> list[Row]:
    """Runs outside the range found in the recorded telemetry, newest first."""
    if rule is None:
        return []
    found = []
    for run, closed in rule_engine.episodes(list(reversed(readings)), rule):
        values = [float(r["temperature_c"]) for r in run]
        low, high = min(values), max(values)
        over = max(
            high - rule.max_c if rule.max_c is not None else 0.0,
            rule.min_c - low if rule.min_c is not None else 0.0,
        )
        found.append(
            {
                "sensor_id": run[0]["sensor_id"],
                "started_at": run[0]["event_ts"],
                "last_at": run[-1]["event_ts"],
                "readings": len(run),
                "minutes": rule_engine.minutes(run),
                "min_c": low,
                "max_c": high,
                "beyond_c": round(over, 2),
                "open": not closed,
            }
        )
    return sorted(found, key=lambda e: e["started_at"], reverse=True)


def shipment(app: Services, rules: rule_engine.RuleSet, state: Row) -> Row:
    """One shipment with its assessment. Unknown is never called normal."""
    rule = rules.for_profile(state["rule_profile"])
    celsius = state.get("temperature_c")
    if rule is None or celsius is None:
        temperature = "unknown"
    else:
        temperature = "breach" if rule.breaches(float(celsius)) else "in_range"
    readings = history(app, state["shipment_id"])
    inside = sum(not rule.breaches(float(r["temperature_c"])) for r in readings) if rule else 0
    late = late_minutes(state)
    return {
        **state,
        "temperature": temperature,
        "limits": limits(rule),
        "late_minutes": late,
        "is_late": late > rules.delay.minutes,
        "readings": len(readings),
        "readings_in_range": inside if rule else None,
        "history": readings,
    }


def incidents(app: Services, rules: rule_engine.RuleSet, shipments: dict[str, Row]) -> list[Row]:
    found = []
    for item in query(app, "open_incidents"):
        sid = item["shipment_id"]
        if sid not in shipments:
            states = query(app, "shipment_state", shipment_id=sid)
            shipments[sid] = shipment(app, rules, states[0])
        state = shipments[sid]
        rule = rules.for_profile(state["rule_profile"])
        match = next(
            (
                e
                for e in excursions(state["history"], rule)
                if e["sensor_id"] == item["sensor_id"] and e["started_at"] == item["opened_at"]
            ),
            None,
        )
        found.append(
            {
                **item,
                "cargo_type": state["cargo_type"],
                "registration": state["registration"],
                "origin": state["origin"],
                "destination": state["destination"],
                "limits": state["limits"],
                "excursion": match,
            }
        )
    return sorted(found, key=lambda i: (i["severity"] != "incident", i["opened_at"]))


def passages(app: Services) -> list[Row]:
    """The current, indexed documents, as the assistant can cite them."""
    with app.reader.connect() as connection:
        rows = connection.execute(
            text("SELECT * FROM semantic.v_policy_chunks ORDER BY doc_id, version_id, position")
        ).mappings()
        return [json_row(row) for row in rows]


def verified_at(app: Services) -> dict[int, str]:
    """When each version was last confirmed searchable. Manifest tables need the loader."""
    with app.loader.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT p.version_id, MAX(p.verified_at) AS verified_at FROM dbo.publications p "
                "JOIN dbo.embedding_profiles e ON e.profile_id = p.profile_id AND e.is_live = 1 "
                "GROUP BY p.version_id"
            )
        ).mappings()
        return {r["version_id"]: json_row(r)["verified_at"] for r in rows}


def loaded(value: str | None) -> Any:
    try:
        return json.loads(value) if value else None
    except json.JSONDecodeError:
        return value


def audit_state(events: list[Row]) -> str:
    """ok, unverified, error or incomplete, from what was actually recorded."""
    answer = next((e["output"] for e in events if e["type"] == "answer"), None)
    status = answer.get("status") if isinstance(answer, dict) else None
    failed = any(e["type"] == "tool_result" and "error" in (e["output"] or {}) for e in events)
    if failed or status in ("quota_exceeded", "llm_unavailable", "withheld"):
        return "error"
    if any(e["type"] == "request" for e in events) and status is None:
        return "incomplete"
    decisions = [e["output"] for e in events if e["type"] == "decision"]
    if len(decisions) < sum(e["type"] == "decision_intent" for e in events):
        return "incomplete"
    # A refused repeat beside an applied decision is not a failure.
    if decisions and not any(isinstance(d, dict) and d.get("applied") for d in decisions):
        return "error"
    return "unverified" if status in ("unverified", "insufficient") else "ok"


def audit_requests(events: list[Row]) -> list[Row]:
    groups: dict[str, list[Row]] = {}
    for event in events:
        parsed = {**event, "input": loaded(event["input"]), "output": loaded(event["output"])}
        groups.setdefault(event["request_id"], []).append(parsed)
    found = []
    for request_id, group in groups.items():
        group.sort(key=lambda e: e["at"])
        question = next((e["input"] for e in group if e["type"] == "request"), None)
        found.append(
            {
                "request_id": request_id,
                "session_id": group[0]["session_id"],
                "at": group[0]["at"],
                "title": question or group[0]["type"].replace("_", " "),
                "state": audit_state(group),
                "tools": [e["tool"] for e in group if e["type"] == "tool_call"],
                "events": group,
            }
        )
    return sorted(found, key=lambda g: g["at"], reverse=True)


def cited(summary: str, recommendations: list[Row], evidence: list[Row]) -> list[str]:
    used = set(re.findall(r"\b[SRFAIPW]\d+\b", summary))
    used.update(i for item in recommendations for i in item["evidence"])
    return [e["id"] for e in evidence if e["id"] in used]
