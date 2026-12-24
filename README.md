# PolarOps

A control tower for cold-chain logistics. It watches refrigerated shipments, checks them against company policy, and answers questions with the evidence behind each answer. It runs on your own machine, and all business data is synthetic.

![Operations dashboard](assets/operations.png)

## The problem

Chilled and frozen goods spoil when they get warm. The facts needed to act are spread across sensor readings, shipment records, policy documents and weather. PolarOps puts them in one place and shows which shipment needs attention first.

## Architecture

![PolarOps architecture](assets/architecture.png)

Click the diagram to enlarge it.

1. **Data in.** A command-line loader reads CSV feeds into SQL Server.
2. **Documents in.** An indexer reads policy files (PDF, Markdown, TXT, CSV, XLSX), splits them into passages, records them in SQL Server and stores a vector for each one.
3. **Rules.** Plain Python code checks temperatures and delays. No AI is involved.
4. **Questions.** A LangGraph assistant picks tools, collects evidence and writes an answer.
5. **Screen.** A Next.js app shows everything through a FastAPI backend.

## Screens

### Incidents

The breach, the rule it broke and the response that policy requires.

![Incidents](assets/incidents.png)

### Dispatch

Ask a question and see the findings and sources. This screenshot uses the offline demo, so no language model wrote the answer.

![Dispatch](assets/dispatch.png)

### Fleet

![Fleet](assets/fleet.png)

### Knowledge

![Knowledge](assets/knowledge.png)

## Tools

| Tool | What it does here |
|---|---|
| **Python 3.13** | The backend language |
| **uv** | Installs Python packages from a lock file |
| **SQL Server** | Stores shipments, readings, incidents, approvals and the audit log |
| **Docker Compose** | Runs SQL Server locally, reachable only from this machine |
| **SQLAlchemy, pyodbc** | Connect Python to the database |
| **Alembic** | Versions the database schema |
| **FastAPI, Uvicorn** | Serve the HTTP API |
| **Pydantic** | Validates settings |
| **BGE-M3** (sentence-transformers) | Turns text into vectors, on your machine |
| **Pinecone** or a local store | Ranks passages by similarity |
| **pypdf, openpyxl** | Read PDF and Excel policies |
| **LangGraph** | Controls the assistant's steps |
| **Gemini** | Plans and writes answers (optional) |
| **Open-Meteo, httpx** | Current weather at a shipment's last position |
| **Next.js, React, TypeScript** | The web app |
| **Tailwind CSS, Radix UI, Recharts, Lucide** | Styling, components, charts and icons |
| **Ruff, mypy** | Lint and type checks |

## Engineering, in plain words

**Safe to load twice.** Loading the same file again does not create duplicate rows. A row that conflicts with stored data is set aside for review.

**Small permissions.** Each database job has its own login with only the rights it needs. Queries are parameterized, which blocks SQL injection.

**Rules decide, the model explains.** Temperature and delay limits live in [`data/rules/rules.toml`](data/rules/rules.toml), each with the policy sentence it comes from. The language model cannot change them.

| Cargo | Allowed | Recorded as an incident after |
|---|---|---|
| Chilled | 2 to 8 °C | 30 minutes |
| Frozen | -18 °C or colder | 15 minutes |

A shipment is late when its estimated arrival is more than 60 minutes after plan.

**The right policy version.** SQL first picks the version in force on the date. The vector search then ranks only that text.

**All or nothing indexing.** New passages are uploaded and verified before they are served. If a step fails, the old version stays in use.

**Cited answers.** Every piece of evidence has an ID. A recommendation that cites an unknown ID is removed, and a summary with bad citations is marked unverified.

**Honest failures.** If search, weather or the model is unavailable, the app says so. It does not fill the gap with a guess.

**Bounded assistant.** One question allows at most 4 rounds of tool use and 8 tool calls.

**A person approves.** The assistant can only propose an action. An approved action is recorded as simulated, and nothing is sent.

**Audit log.** Questions, tool calls and decisions are recorded. A tool does not run if its call cannot be recorded.

**Local only.** The web app refuses requests that are not addressed to `localhost` or `127.0.0.1`.

## Run it

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Node 20 or newer, Docker and ODBC Driver 17 or 18 for SQL Server. The embedding model is about 2.3 GB and downloads once.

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

In a second terminal, run these and then open http://127.0.0.1:3000:

```
cd web
npm install
npm run build
npm run start
```

`data/fixtures/appended` and `data/fixtures/updates` hold later batches for trying incremental loads. `uv run python -m polarops.fixtures data/fixtures` regenerates all of them.

### Live services (optional)

Without these, the assistant runs as an offline demo with no language model and no weather.

```
LIVE_CALLS_ENABLED=true
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-3.5-flash-lite
```

Google may use free-tier Gemini input, so send only synthetic data. For Pinecone, set `VECTOR_STORE=pinecone`, `PINECONE_API_KEY` and `PINECONE_INDEX_NAME` (an existing dense index, 1024 dimensions, cosine), and index with `--store pinecone`.

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC-BY 4.0).

## Limits

- All business data is made up.
- Scanned documents are not read (no OCR).
- Approved actions are simulated.
- There is no live sensor feed. Data arrives in CSV batches.

## Project layout

| Path | Contents |
|---|---|
| `src/polarops/` | Python backend |
| `web/` | Next.js frontend |
| `migrations/` | Database schema |
| `prompts/` | Assistant prompts |
| `data/` | Synthetic data, policies and rules |
| `assets/` | Screenshots used in this README |

## Author

Divyanshu (divyanshutiwari281@gmail.com)
