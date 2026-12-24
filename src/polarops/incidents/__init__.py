"""Open and close incidents from stored telemetry. Safe to rerun."""

from dataclasses import dataclass
from datetime import UTC
from typing import Any

from sqlalchemy import Engine, text

from polarops import rules as rule_engine
from polarops.db import json_row


@dataclass
class IncidentReport:
    evaluated: int = 0
    opened: int = 0
    closed: int = 0


def _naive(value: str) -> Any:
    return rule_engine.when(value).astimezone(UTC).replace(tzinfo=None)


def detect(loader: Engine, reader: Engine, rules: rule_engine.RuleSet) -> IncidentReport:
    """Evaluations and incidents commit together, so a crash loses nothing."""
    report = IncidentReport()
    with loader.connect() as connection:
        shipments = connection.execute(
            text(
                "SELECT s.shipment_id, c.rule_profile FROM dbo.shipments s "
                "JOIN dbo.cargo_types c ON c.cargo_type_id = s.cargo_type_id"
            )
        ).all()
    for shipment_id, profile in shipments:
        rule = rules.for_profile(profile)
        if rule is None:
            continue
        key = {"rule": rule.id, "version": rules.version}
        with loader.begin() as connection:
            readings = [
                json_row(row)
                for row in connection.execute(
                    text(
                        "SELECT t.event_id, t.sensor_id, t.event_ts, t.temperature_c, "
                        "t.payload_hash, CASE WHEN e.event_id IS NULL THEN 1 ELSE 0 END AS pending "
                        "FROM dbo.telemetry_events t LEFT JOIN dbo.rule_evaluations e "
                        "ON e.event_id = t.event_id AND e.rule_id = :rule "
                        "AND e.rule_version = :version AND e.payload_hash = t.payload_hash "
                        "WHERE t.shipment_id = :shipment"
                    ),
                    {**key, "shipment": shipment_id},
                ).mappings()
            ]
            pending = [r for r in readings if r["pending"]]
            if not pending:
                continue
            for reading in pending:
                connection.execute(
                    text(
                        "INSERT INTO dbo.rule_evaluations "
                        "(event_id, rule_id, rule_version, payload_hash, breach) "
                        "VALUES (:event, :rule, :version, :hash, :breach)"
                    ),
                    {
                        **key,
                        "event": reading["event_id"],
                        "hash": reading["payload_hash"],
                        "breach": rule.breaches(reading["temperature_c"]),
                    },
                )
            report.evaluated += len(pending)
            latest = max(rule_engine.when(r["event_ts"]) for r in readings)
            policy = rule_engine.policy_in_force(reader, latest.date())
            body = " ".join(policy.get(rule.doc_id, "").split())
            unverified = not all(q in body for q in (rule.quote, rule.duration_quote))
            for run, ended in rule_engine.episodes(readings, rule):
                values = {
                    **key,
                    "shipment": shipment_id,
                    "sensor": run[0]["sensor_id"],
                    "event": run[0]["event_id"],
                    "severity": "incident"
                    if rule_engine.minutes(run) > rule.record_after_minutes
                    else "excursion",
                    "status": "closed" if ended else "open",
                    "opened": _naive(run[0]["event_ts"]),
                    "closed": _naive(ended["event_ts"]) if ended else None,
                    "unverified": unverified,
                }
                ids = {r["event_id"] for r in run}
                existing = [
                    row
                    for row in connection.execute(
                        text(
                            "SELECT incident_id, opening_event_id, status FROM dbo.incidents "
                            "WHERE shipment_id = :shipment AND rule_id = :rule "
                            "AND rule_version = :version AND sensor_id = :sensor"
                        ),
                        values,
                    )
                    if row.opening_event_id in ids
                ]
                if existing:
                    connection.execute(
                        text(
                            "UPDATE dbo.incidents SET severity = :severity, status = :status, "
                            "closed_at = :closed WHERE incident_id = :id"
                        ),
                        {**values, "id": existing[0].incident_id},
                    )
                    report.closed += existing[0].status == "open" and ended is not None
                else:
                    connection.execute(
                        text(
                            "INSERT INTO dbo.incidents (shipment_id, sensor_id, "
                            "opening_event_id, rule_id, rule_version, severity, status, "
                            "opened_at, closed_at, policy_unverified) VALUES (:shipment, "
                            ":sensor, :event, :rule, :version, :severity, :status, :opened, "
                            ":closed, :unverified)"
                        ),
                        values,
                    )
                    report.opened += 1
    return report
