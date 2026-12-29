"""The HTTP layer for the web app. Run with: python -m polarops.api"""

import os
import re
import tempfile
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from polarops import audit, incidents, rules
from polarops.agent import Services, build
from polarops.api import views
from polarops.config import AppSettings
from polarops.db import ROOT
from polarops.documents import parsers
from polarops.documents.model import DocumentError, Metadata
from polarops.documents.parsers import SIDECAR
from polarops.weather import ATTRIBUTION

POLICIES = ROOT / "data" / "policies"
SUFFIXES = (".pdf", ".md", ".txt", ".csv", ".xlsx")
MAX_UPLOAD = 20 * 1024 * 1024
LOCAL_HOSTS = ["127.0.0.1", "localhost"]
SESSION = r"^web-[a-f0-9]{12}$"

_state: dict[str, Any] = {}
_indexing = threading.Lock()


def _app() -> Services:
    app: Services = _state["app"]
    return app


def _rules() -> rules.RuleSet:
    found: rules.RuleSet = _state["rules"]
    return found


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    _state["app"] = build()
    _state["rules"] = rules.load()
    yield


api = FastAPI(title="PolarOps", lifespan=lifespan)
api.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)


@api.middleware("http")
async def local_writes_only(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """A page on another site must not approve, upload or spend quota through this machine.

    The custom header forces a preflight, which is never granted.
    """
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        foreign = origin is not None and urlsplit(origin).hostname not in LOCAL_HOSTS
        if foreign or request.headers.get("x-polarops") != "1":
            return JSONResponse({"detail": "refused"}, status_code=403)
    return await call_next(request)


@api.exception_handler(Exception)
async def failed(_: Request, error: Exception) -> JSONResponse:
    # Only the type: a message could carry settings or document text.
    return JSONResponse({"detail": type(error).__name__}, status_code=503)


@api.get("/health")
def health() -> JSONResponse:
    try:
        with _app().reader.connect() as connection:
            connection.execute(text("SELECT 1")).scalar_one()
    except SQLAlchemyError:
        return JSONResponse(
            {"status": "unavailable", "database": "unavailable"},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        {"status": "ok", "database": "ok"}, headers={"Cache-Control": "no-store"}
    )


@api.get("/api/status")
def status() -> dict[str, Any]:
    app, config, rule_set = _app(), AppSettings(), _rules()
    return {
        "provider": app.llm.name,
        "offline": app.llm.name.startswith("offline"),
        "live_calls": config.live_calls_enabled,
        "gemini_key_set": bool(config.gemini_api_key.get_secret_value()),
        "vector_store": config.vector_store,
        "search_problem": app.search_problem,
        "usage": getattr(app.llm, "usage", None),
        "weather_attribution": ATTRIBUTION,
        "rules": [views.limits(r) for r in rule_set.temperature],
        "delay_minutes": rule_set.delay.minutes,
    }


@api.get("/api/fleet")
def fleet() -> dict[str, Any]:
    """Active shipments with their readings, and the open incidents."""
    app, rule_set = _app(), _rules()
    found = {
        s["shipment_id"]: views.shipment(app, rule_set, s) for s in views.query(app, "active_fleet")
    }
    active = list(found.values())
    return {
        "shipments": active,
        "incidents": views.incidents(app, rule_set, found),
        "generated_at": datetime.now(UTC).isoformat(),
    }


@api.get("/api/shipments/{shipment_id}")
def shipment(shipment_id: str) -> dict[str, Any]:
    app, rule_set = _app(), _rules()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", shipment_id):
        raise HTTPException(404, "not found")
    states = views.query(app, "shipment_state", shipment_id=shipment_id.upper())
    if not states:
        raise HTTPException(404, "not found")
    found = views.shipment(app, rule_set, states[0])
    rule = rule_set.for_profile(found["rule_profile"])
    return {
        **found,
        "excursions": views.excursions(found["history"], rule),
        "incidents": [
            i for i in views.query(app, "open_incidents") if i["shipment_id"] == shipment_id.upper()
        ],
    }


@api.get("/api/incidents")
def incident_queue() -> dict[str, Any]:
    app, rule_set = _app(), _rules()
    in_force = rules.policy_in_force(app.reader, datetime.now(UTC).date())
    return {
        "incidents": views.incidents(app, rule_set, {}),
        "response_policy": in_force.get("breach-response.pdf", ""),
        "approvals": app.approvals.recent(),
    }


@api.post("/api/incidents/detect")
def detect() -> dict[str, Any]:
    app = _app()
    return asdict(incidents.detect(app.loader, app.reader, _rules()))


class Question(BaseModel):
    session_id: str = Field(pattern=SESSION)
    question: str = Field(min_length=1, max_length=2000)


@api.post("/api/ask")
def ask(body: Question) -> dict[str, Any]:
    answer = _app().agent.ask(body.session_id, body.question)
    return {
        **asdict(answer),
        "cited": views.cited(answer.summary, answer.recommendations, answer.evidence),
    }


@api.get("/api/progress")
def progress(session_id: str) -> dict[str, Any]:
    """Tool events the audit log really holds for this session's newest request."""
    events = [e for e in audit.read(_app().auditor, 100) if e["session_id"] == session_id]
    groups = views.audit_requests(events)
    return {"request": groups[0] if groups else None}


@api.get("/api/approvals")
def approvals() -> list[dict[str, Any]]:
    return _app().approvals.recent()


class Decision(BaseModel):
    session_id: str = Field(pattern=SESSION)
    approve: bool


@api.post("/api/approvals/{approval_id}")
def decide(approval_id: str, body: Decision) -> dict[str, Any]:
    if not _app().approvals.decide(body.session_id, approval_id, body.approve):
        raise HTTPException(409, "already decided")
    return {"status": "approved" if body.approve else "rejected"}


@api.get("/api/knowledge")
def knowledge() -> dict[str, Any]:
    app = _app()
    when = views.verified_at(app)
    documents: dict[tuple[str, int], dict[str, Any]] = {}
    for p in views.passages(app):
        key = (p["doc_id"], p["version_id"])
        if key not in documents:
            documents[key] = {
                "doc_id": p["doc_id"],
                "title": p["title"],
                "format": p["format"],
                "version": p["declared_version"],
                "revision": p["revision"],
                "effective_from": p["effective_from"],
                "synthetic": p["synthetic"],
                "indexed_at": when.get(p["version_id"]),
                "passages": [],
            }
        documents[key]["passages"].append(
            {
                "chunk_id": p["chunk_id"],
                "section": views.loaded(p["section"]),
                "text": p["text"],
                "page": p["page"],
                "row_from": p["row_from"],
                "row_to": p["row_to"],
            }
        )
    indexed = {doc for doc, _ in documents}
    files = [
        f.name
        for f in POLICIES.iterdir()
        if f.is_file() and f.suffix.lower() in SUFFIXES and f.name.lower() not in indexed
    ]
    return {"documents": list(documents.values()), "not_indexed": sorted(files)}


@api.post("/api/knowledge/upload")
async def upload(
    file: UploadFile,
    replace: bool = False,
    version: Annotated[str, Form()] = "",
    effective_from: Annotated[str, Form()] = "",
) -> dict[str, str]:
    name = Path((file.filename or "").replace("\\", "/")).name
    if not re.fullmatch(r"[\w][\w .()-]{0,120}", name) or not name.lower().endswith(SUFFIXES):
        raise HTTPException(422, "use a .pdf, .md, .txt, .csv or .xlsx file with a plain name")
    data = await file.read(MAX_UPLOAD + 1)
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(422, "the file is empty or over 20 MB")
    target = POLICIES / name
    if target.exists() and not replace:
        raise HTTPException(409, "a file with this name already exists")
    if not _indexing.acquire(blocking=False):
        raise HTTPException(409, "indexing is running, try again when it ends")
    try:
        _publish_file(target, data, version.strip(), effective_from.strip())
    finally:
        _indexing.release()
    return {"name": name}


def _publish_file(target: Path, data: bytes, version: str, effective_from: str) -> None:
    """Parse a staged copy first, so a bad upload never overwrites a good policy."""
    sidecar = target.with_name(target.name + SIDECAR)
    described = None
    try:
        raw = sidecar.read_bytes().removeprefix(b"\xef\xbb\xbf") if sidecar.exists() else b""
        old = Metadata.model_validate_json(raw) if raw else None
        if old or version or effective_from:
            # New text must not be cited under the old version and date.
            if not version or not effective_from:
                raise HTTPException(422, "give the new version and effective date")
            base = old or Metadata()
            described = Metadata.model_validate(
                base.model_dump() | {"version": version, "effective_from": effective_from}
            )
    except ValidationError:
        raise HTTPException(422, "the version or effective date is not valid") from None
    if (
        old
        and described
        and old.effective_from
        and described.effective_from
        and (described.version == old.version or described.effective_from <= old.effective_from)
    ):
        detail = f"use a new version and a date after {old.effective_from} (now {old.version})"
        raise HTTPException(422, detail)
    with tempfile.TemporaryDirectory(dir=POLICIES.parent) as folder:
        staged = Path(folder) / target.name
        staged.write_bytes(data)
        staged_sidecar = staged.with_name(sidecar.name)
        if described:
            staged_sidecar.write_text(described.model_dump_json(indent=2), encoding="utf-8")
        try:
            parsers.parse(staged, Path(folder))
        except DocumentError as error:
            raise HTTPException(422, f"the file was not saved: {error.kind}") from None
        if described:
            os.replace(staged_sidecar, sidecar)
        os.replace(staged, target)


@api.post("/api/knowledge/index")
def index() -> dict[str, Any]:
    """Runs the existing sync. It reports only when it finishes."""
    from polarops.index.sync import Indexer, IndexRefused

    app = _app()
    if app.retriever is None:
        raise HTTPException(503, app.search_problem or "policy search is off")
    if not _indexing.acquire(blocking=False):
        raise HTTPException(409, "indexing is already running")
    try:
        report = Indexer(app.loader, app.retriever.store, app.retriever.embedder).sync(POLICIES)
    except IndexRefused as error:
        raise HTTPException(409, str(error)) from None
    finally:
        _indexing.release()
    # asdict deep-copies, and a DocumentError cannot be copied.
    counts = asdict(replace(report, errors=[]))
    return {**counts, "errors": [str(e) for e in report.errors]}


@api.get("/api/audit")
def audit_log() -> list[dict[str, Any]]:
    return views.audit_requests(audit.read(_app().auditor, 500))
