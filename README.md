# PolarOps

A local cold-chain logistics and compliance intelligence platform. It combines shipment telemetry, company policy documents, weather and deterministic rules behind a conversational assistant. All business data is synthetic.

## Features

- Incremental, idempotent CSV ingestion into SQL Server, with conflict quarantine.
- Read-only semantic views, one least-privilege login per role, parameterized queries.
- PDF, Markdown, TXT, CSV and XLSX policy parsing with citation references (no OCR).
- BGE-M3 embeddings, indexed incrementally into a local store or Pinecone.
- Retrieval of the policy version in force on a date.
- Temperature and delay rules, incidents, approvals and an audit log.
- A LangGraph assistant on Gemini, with an offline demo mode.
- A Next.js control tower over a FastAPI layer.

## Requirements

Python 3.13, [uv](https://docs.astral.sh/uv/), Node 20 or newer, Docker, and ODBC Driver 17 or 18 for SQL Server. The embedding model is about 2.3 GB and downloads once.

## Setup

Copy `.env.example` to `.env`. Read the SQL Server license, set `ACCEPT_EULA=Y`, and set a different strong password (8 characters or more, mixed types) for each of the six `SQL_*_PASSWORD` entries.

```
uv sync --group embeddings
docker compose up -d
uv run python -m polarops.db
uv run python -m polarops.ingest load vehicles data/fixtures/initial/vehicles.csv --source-system sim-telematics
uv run python -m polarops.ingest load cargo_types data/fixtures/initial/cargo_types.csv --source-system sim-telematics
uv run python -m polarops.ingest load shipments data/fixtures/initial/shipments.csv --source-system sim-telematics
uv run python -m polarops.ingest load telemetry data/fixtures/initial/telemetry.csv --source-system sim-telematics
uv run python -m polarops.index data/policies
uv run python -m polarops.incidents
uv run python -m polarops.api
```

In a second terminal, then open http://127.0.0.1:3000:

```
cd web
npm install
npm run build
npm run start
```

`data/fixtures/appended` and `data/fixtures/updates` hold later batches for trying incremental loads. `uv run python -m polarops.fixtures data/fixtures` regenerates all of them.

## Live services

Without these, the assistant runs as an offline demo (no language model, no weather):

```
LIVE_CALLS_ENABLED=true
GEMINI_API_KEY=your-key
```

Free-tier Gemini input may be used by Google, so send only synthetic data. For Pinecone, set `VECTOR_STORE=pinecone`, `PINECONE_API_KEY` and `PINECONE_INDEX_NAME` (an existing dense index, 1024, cosine), and index with `--store pinecone`.

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC-BY 4.0).

## Layout

| Path | Contents |
|---|---|
| `src/polarops/` | Python backend |
| `web/` | Next.js frontend |
| `migrations/` | database schema |
| `prompts/` | assistant prompts |
| `data/` | synthetic data, policies and rules |

## Author

Divyanshu (divyanshutiwari281@gmail.com)
