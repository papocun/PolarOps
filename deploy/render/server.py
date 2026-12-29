"""Public synthetic fleet API for the small Render Postgres deployment."""

import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

SEED = Path(__file__).resolve().parents[2] / "web/lib/hosted-demo.json"


def connect():
    return psycopg.connect(
        os.environ["DATABASE_URL"], connect_timeout=4, options="-c statement_timeout=4000"
    )


@asynccontextmanager
async def lifespan(_):
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(740013)")
        conn.execute("""CREATE TABLE IF NOT EXISTS public_demo (
                        kind text NOT NULL, id text NOT NULL, body jsonb NOT NULL,
                        PRIMARY KEY (kind, id))""")
        records = [
            ("shipment", s["shipment_id"], seed["/shipments/" + s["shipment_id"]])
            for s in seed["/fleet"]["shipments"]
        ]
        records.extend(
            ("incident", str(i["incident_id"]), i) for i in seed["/incidents"]["incidents"]
        )
        records.extend(("document", d["doc_id"], d) for d in seed["/knowledge"]["documents"])
        status = dict(
            seed["/status"],
            provider="PostgreSQL evidence search",
            vector_store="postgres",
            search_problem="",
            offline=True,
        )
        records += [
            ("config", "status", status),
            ("config", "response", seed["/incidents"]["response_policy"]),
        ]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO public_demo VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                [(kind, key, Jsonb(value)) for kind, key, value in records],
            )
            cur.execute(
                """INSERT INTO public_demo VALUES ('config','generated_at',%s)
                   ON CONFLICT (kind,id) DO UPDATE SET body=EXCLUDED.body
                   WHERE public_demo.body < EXCLUDED.body""",
                (Jsonb(seed["/fleet"]["generated_at"]),),
            )
    yield


app = FastAPI(title="PolarOps hosted fleet", lifespan=lifespan)


@app.get("/health")
def health():
    try:
        with connect() as conn:
            ready = conn.execute(
                "SELECT 1 FROM public_demo WHERE kind='config' AND id='status'"
            ).fetchone()
    except psycopg.Error:
        ready = None
    state = "ok" if ready else "unavailable"
    return JSONResponse(
        {"status": state, "database": state},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


def records(conn, kind):
    return [
        r[0]
        for r in conn.execute("SELECT body FROM public_demo WHERE kind=%s ORDER BY id", (kind,))
    ]


def record(conn, kind, key):
    row = conn.execute(
        "SELECT body FROM public_demo WHERE kind=%s AND id=%s", (kind, key)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Record not found")
    return row[0]


@app.get("/api/fleet")
def fleet():
    with connect() as conn:
        return dict(
            shipments=records(conn, "shipment"),
            incidents=records(conn, "incident"),
            generated_at=record(conn, "config", "generated_at"),
        )


@app.get("/api/shipments/{shipment_id}")
def shipment(shipment_id: str):
    with connect() as conn:
        return record(conn, "shipment", shipment_id.upper())


@app.get("/api/incidents")
def incidents():
    with connect() as conn:
        return dict(
            incidents=records(conn, "incident"),
            approvals=[],
            response_policy=record(conn, "config", "response"),
        )


@app.get("/api/knowledge")
def knowledge():
    with connect() as conn:
        return dict(documents=records(conn, "document"), not_indexed=[])


@app.get("/api/status")
def status():
    with connect() as conn:
        return record(conn, "config", "status")


@app.get("/api/progress")
def progress():
    return {"request": None}


@app.get("/api/audit")
@app.get("/api/approvals")
def empty():
    return []


class Question(BaseModel):
    session_id: str = Field(pattern=r"^web-[a-f0-9]{12}$")
    question: str = Field(min_length=1, max_length=2000)


@app.post("/api/ask")
def ask(body: Question):
    question = body.question.strip()
    shipment_ids = set(re.findall(r"\bSHP-\d+\b", question.upper()))
    evidence = []
    with connect() as conn:
        if shipment_ids:
            for sid in sorted(shipment_ids)[:5]:
                found = conn.execute(
                    "SELECT body FROM public_demo WHERE kind='shipment' AND id=%s", (sid,)
                ).fetchone()
                if found:
                    s = found[0]
                    temperature = s["temperature_c"]
                    measurement = f"{temperature} °C" if temperature is not None else "no reading"
                    evidence.append(
                        dict(
                            kind="shipment",
                            text=f"{sid}: {s['origin']} to {s['destination']}; "
                            f"{measurement}, {s['temperature']}.",
                        )
                    )
        elif re.search(r"\b(incident|incidents|fleet|risk)\b", question, re.I):
            for i in records(conn, "incident"):
                evidence.append(
                    dict(
                        kind="incident",
                        text=f"{i['shipment_id']}: {i['rule_id']}, "
                        f"probe {i['sensor_id']}, opened {i['opened_at']}.",
                    )
                )
        else:
            rows = conn.execute(
                """
                SELECT d.id, p->>'text' FROM public_demo d,
                    LATERAL jsonb_array_elements(d.body->'passages') p,
                    websearch_to_tsquery('english', %s) q
                WHERE d.kind='document' AND to_tsvector('english',p->>'text') @@ q
                ORDER BY ts_rank(to_tsvector('english',p->>'text'),q) DESC,d.id LIMIT 3
            """,
                (question,),
            )
            evidence.extend(
                dict(kind="policy", citation=doc, text=text[:800]) for doc, text in rows
            )
    for index, item in enumerate(evidence, 1):
        item["id"] = f"E{index}"
    summary = " ".join(f"{e['text']} [{e['id']}]" for e in evidence)
    return dict(
        status="ok" if evidence else "insufficient",
        summary=summary or "No matching record. Try a shipment ID or a short policy keyword.",
        model="PostgreSQL evidence search",
        evidence=evidence,
        cited=[e["id"] for e in evidence],
        findings=[],
        recommendations=[],
        approvals=[],
        trace=[],
        missing=[],
    )
