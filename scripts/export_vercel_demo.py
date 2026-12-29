"""Export the public, synthetic January fixture for the hosted read-only dashboard."""

import csv
import json
from pathlib import Path

from polarops import rules
from polarops.api.views import excursions, late_minutes, limits
from polarops.documents.parsers import parse_folder

ROOT = Path(__file__).resolve().parents[1]


def rows(name):
    fixtures = ROOT / "data/fixtures"
    paths = [fixtures / "initial" / f"{name}.csv"]
    supplement = fixtures / "dashboard" / f"{name}.csv"
    if supplement.exists():
        paths.append(supplement)
    result = []
    for path in paths:
        with path.open(encoding="utf-8", newline="") as stream:
            result.extend(csv.DictReader(stream))
    return result


def main():
    vehicles = {v["vehicle_id"]: v["registration"] for v in rows("vehicles")}
    cargo = {c["cargo_type_id"]: c for c in rows("cargo_types")}
    ruleset = rules.load()
    docs, errors = parse_folder(ROOT / "data/policies")
    assert not errors, errors
    documents = []
    for doc in docs:
        passages = [
            dict(
                chunk_id=f"{doc.doc_id}-{n}",
                text=b.text,
                section=b.section,
                page=b.page,
                row_from=b.row,
                row_to=b.end_row,
            )
            for n, b in enumerate(doc.blocks, 1)
        ]
        documents.append(
            dict(
                doc_id=doc.doc_id,
                title=doc.title,
                format=doc.format,
                version=doc.version,
                revision=1,
                effective_from=str(doc.effective_from),
                synthetic=True,
                indexed_at=None,
                passages=passages,
            )
        )
    response = next(d for d in docs if d.doc_id == "breach-response.pdf")
    shipments, incidents, api = [], [], {}
    for s in rows("shipments"):
        if s["status"] not in {"in_transit", "delayed"}:
            continue
        sid = s["shipment_id"]
        history = []
        for n, raw in enumerate(rows("telemetry"), 1):
            if raw["shipment_id"] != sid:
                continue
            try:
                values = {
                    k: float(raw[k])
                    for k in ("temperature_c", "latitude", "longitude", "delay_probability")
                }
            except ValueError:
                continue
            if abs(values["latitude"]) <= 90 and abs(values["longitude"]) <= 180:
                history.append(dict(raw, **values, event_id=n, ingested_at=raw["event_ts"]))
        history.sort(key=lambda r: r["event_ts"])
        latest = history[-1] if history else {}
        c = cargo[s["cargo_type_id"]]
        rule = ruleset.for_profile(c["rule_profile"])
        runs = excursions(history, rule)
        temp = latest.get("temperature_c")
        ship = dict(
            s,
            registration=vehicles[s["vehicle_id"]],
            cargo_type=c["name"],
            history=history,
            event_ts=latest.get("event_ts"),
            temperature_c=temp,
            delay_probability=latest.get("delay_probability"),
            limits=limits(rule),
            readings=len(history),
            late_minutes=late_minutes(s),
            is_late=late_minutes(s) > ruleset.delay.minutes,
            temperature="unknown"
            if temp is None
            else "breach"
            if rule.breaches(temp)
            else "in_range",
            readings_in_range=sum(not rule.breaches(r["temperature_c"]) for r in history),
        )
        shipments.append(ship)
        current = []
        for run in runs:
            if run["open"]:
                current.append(
                    dict(
                        incident_id=len(incidents) + len(current) + 1,
                        shipment_id=sid,
                        sensor_id=run["sensor_id"],
                        rule_id=rule.id,
                        rule_version=1,
                        opened_at=run["started_at"],
                        excursion=run,
                        limits=limits(rule),
                        severity="incident"
                        if run["minutes"] > rule.record_after_minutes
                        else "excursion",
                        policy_unverified=True,
                        data_origin="synthetic",
                        **{
                            k: ship[k]
                            for k in ("cargo_type", "registration", "origin", "destination")
                        },
                    )
                )
        incidents.extend(current)
        api[f"/shipments/{sid}"] = dict(ship, excursions=runs, incidents=current)
    api.update(
        {
            "/fleet": dict(
                shipments=shipments,
                incidents=incidents,
                generated_at=max(s["event_ts"] for s in shipments if s["event_ts"]),
            ),
            "/incidents": dict(
                incidents=incidents,
                approvals=[],
                response_policy=" ".join(b.text for b in response.blocks),
            ),
            "/knowledge": dict(documents=documents, not_indexed=[]),
            "/audit": [],
            "/approvals": [],
            "/status": dict(
                provider="Read-only hosted demo",
                offline=True,
                live_calls=False,
                gemini_key_set=False,
                vector_store="local",
                search_problem="Local backend required",
                weather_attribution="",
                usage=None,
                rules=[limits(r) for r in ruleset.temperature],
                delay_minutes=ruleset.delay.minutes,
            ),
        }
    )
    (ROOT / "web/lib/hosted-demo.json").write_text(
        json.dumps(api, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
