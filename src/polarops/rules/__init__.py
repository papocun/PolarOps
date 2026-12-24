"""Deterministic operational rules. Pure functions; no model is involved."""

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Engine, text

from polarops.db import ROOT


@dataclass(frozen=True)
class TemperatureRule:
    id: str
    profile: str
    record_after_minutes: int
    doc_id: str
    quote: str
    duration_quote: str
    min_c: float | None = None
    max_c: float | None = None

    def breaches(self, celsius: float) -> bool:
        low = self.min_c is not None and celsius < self.min_c
        high = self.max_c is not None and celsius > self.max_c
        return low or high

    @property
    def allowed(self) -> str:
        if self.min_c is None:
            return f"{self.max_c:g} °C or colder"
        return f"{self.min_c:g} to {self.max_c:g} °C"


@dataclass(frozen=True)
class DelayRule:
    id: str
    minutes: int
    doc_id: str
    quote: str


@dataclass(frozen=True)
class RuleSet:
    version: int
    temperature: tuple[TemperatureRule, ...]
    delay: DelayRule

    def for_profile(self, profile: str) -> TemperatureRule | None:
        return next((r for r in self.temperature if r.profile == profile), None)


@dataclass(frozen=True)
class Finding:
    rule_id: str
    rule_version: int
    kind: str  # temperature, late or unknown
    detail: str
    doc_id: str = ""
    quote: str = ""
    policy_verified: bool = False
    event_ids: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def load() -> RuleSet:
    data = tomllib.loads((ROOT / "data" / "rules" / "rules.toml").read_text(encoding="utf-8"))
    return RuleSet(
        data["version"],
        tuple(TemperatureRule(**rule) for rule in data["temperature"]),
        DelayRule(**data["delay"]),
    )


def when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def episodes(
    readings: Sequence[Mapping[str, Any]], rule: TemperatureRule
) -> list[tuple[list[Mapping[str, Any]], Mapping[str, Any] | None]]:
    """Per probe: each run of out-of-range readings, and the reading that ended it."""
    found: list[tuple[list[Mapping[str, Any]], Mapping[str, Any] | None]] = []
    probes: dict[str, list[Mapping[str, Any]]] = {}
    for reading in sorted(readings, key=lambda r: (when(r["event_ts"]), r["event_id"])):
        probes.setdefault(reading["sensor_id"], []).append(reading)
    for probe in probes.values():
        run: list[Mapping[str, Any]] = []
        for reading in probe:
            if rule.breaches(float(reading["temperature_c"])):
                run.append(reading)
            elif run:
                found.append((run, reading))
                run = []
        if run:
            found.append((run, None))
    return found


def minutes(run: Sequence[Mapping[str, Any]]) -> int:
    return int((when(run[-1]["event_ts"]) - when(run[0]["event_ts"])).total_seconds() // 60)


def evaluate(
    state: Mapping[str, Any],
    readings: Sequence[Mapping[str, Any]],
    rules: RuleSet,
    policy: Mapping[str, str],
) -> list[Finding]:
    """`policy` maps a document id to the text in force, to check each rule's quote."""

    def quoted(doc_id: str, *quotes: str) -> bool:
        body = " ".join(policy.get(doc_id, "").split())
        return all(" ".join(q.split()) in body for q in quotes)

    findings: list[Finding] = []
    rule = rules.for_profile(state["rule_profile"])
    if rule is None:
        findings.append(
            Finding("no-rule", rules.version, "unknown", "no temperature rule for this cargo")
        )
    elif not readings:
        findings.append(
            Finding(
                rule.id,
                rules.version,
                "unknown",
                "no telemetry, so the temperature is unknown, not normal",
            )
        )
    else:
        verified = quoted(rule.doc_id, rule.quote, rule.duration_quote)
        for run, ended in episodes(readings, rule):
            values = [float(r["temperature_c"]) for r in run]
            lasted = minutes(run)
            record = lasted > rule.record_after_minutes
            findings.append(
                Finding(
                    rule.id,
                    rules.version,
                    "temperature",
                    f"probe {run[0]['sensor_id']} read {min(values):g} to {max(values):g} °C "
                    f"(allowed {rule.allowed}) from {run[0]['event_ts']} for {lasted} min "
                    f"over {len(run)} reading(s); "
                    + ("must be recorded as an incident" if record else "an excursion")
                    + (f"; back in range at {ended['event_ts']}" if ended else "; still open"),
                    rule.doc_id,
                    rule.quote,
                    verified,
                    tuple(r["event_id"] for r in run),
                )
            )
    if state.get("planned_eta") and state.get("current_eta"):
        late = when(state["current_eta"]) - when(state["planned_eta"])
        if late.total_seconds() > rules.delay.minutes * 60:
            findings.append(
                Finding(
                    rules.delay.id,
                    rules.version,
                    "late",
                    f"estimated arrival is {int(late.total_seconds() // 60)} min after plan",
                    rules.delay.doc_id,
                    rules.delay.quote,
                    quoted(rules.delay.doc_id, rules.delay.quote),
                )
            )
    return findings


def policy_in_force(reader: Engine, as_of: date) -> dict[str, str]:
    """Document id to the text of its version in force on `as_of`."""
    with reader.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT doc_id, version_id, effective_from, position, text "
                "FROM semantic.v_policy_chunks WHERE effective_from <= :as_of"
            ),
            {"as_of": as_of},
        ).all()
    newest: dict[str, tuple[date, int]] = {}
    for row in rows:
        found = (row.effective_from, row.version_id)
        newest[row.doc_id] = max(newest.get(row.doc_id, found), found)
    texts: dict[str, list[tuple[int, str]]] = {}
    for row in rows:
        if newest[row.doc_id][1] == row.version_id:
            texts.setdefault(row.doc_id, []).append((row.position, row.text))
    return {doc: "\n".join(t for _, t in sorted(parts)) for doc, parts in texts.items()}
