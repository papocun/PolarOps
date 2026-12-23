# PolarOps

A local cold-chain logistics and compliance intelligence platform: shipment telemetry, company policy documents, weather and deterministic rules behind a conversational assistant.

## Status

Work in progress. Available now:

- Validated data contracts for vehicles, cargo types, shipments, telemetry and a reference dataset.
- A seeded synthetic data generator with fixtures for breach, late, conflicting, out-of-order, invalid and orphan cases.
- A reproducible CSV dataset audit.

Planned: incremental ingestion into SQL Server, secured views, document ingestion, vector search, a LangGraph agent and a Streamlit dashboard.

All business data here is synthetic.

## Setup

Needs Python 3.13 and [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run ruff check .
uv run mypy
```

Regenerate the fixtures:

```
uv run python -m polarops.fixtures data/fixtures
```

Audit a CSV file:

```
uv run python -m polarops.dataset_audit data/raw/your-file.csv audit.md
```

## Configuration

Settings and credentials go in a local `.env` file, which git ignores. No credentials are needed to run the tests.

## Layout

| Path | Contents |
|---|---|
| `src/polarops/` | application code |
| `tests/` | automated tests |
| `data/fixtures/` | synthetic input files |
| `prompts/` | versioned assistant prompts |

## Author

Divyanshu (divyanshutiwari281@gmail.com)
