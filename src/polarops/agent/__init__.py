"""The assistant, wired to its local services."""

from dataclasses import dataclass

from sqlalchemy import Engine

from polarops.agent.graph import Agent, Answer
from polarops.agent.llm import LLM, provider
from polarops.agent.tools import Toolbox
from polarops.approvals import Approvals
from polarops.audit import Audit
from polarops.config import AppSettings, SqlSettings
from polarops.db import ROOT, engine_for
from polarops.fleet import FleetQueries
from polarops.retrieval import Retriever
from polarops.rules import load
from polarops.weather import Weather

__all__ = ["Agent", "Answer", "Services", "build"]


@dataclass
class Services:
    agent: Agent
    fleet: FleetQueries
    approvals: Approvals
    audit: Audit
    auditor: Engine
    loader: Engine
    reader: Engine
    llm: LLM
    search_problem: str
    retriever: Retriever | None = None


def _retriever(reader: Engine, app: AppSettings) -> Retriever:
    from polarops.index.live import BgeM3Embedder, LiveSettings, pinecone_store

    embedder = BgeM3Embedder()
    if app.vector_store == "pinecone":
        return Retriever(reader, pinecone_store(LiveSettings()), embedder)
    from polarops.index.local_store import LocalStore

    path = ROOT / "data" / "index" / f"local-{embedder.dimension}.json"
    return Retriever(reader, LocalStore(embedder.dimension, path), embedder)


def build(*, search: bool = True) -> Services:
    sql, app = SqlSettings(), AppSettings()
    reader = engine_for(sql, role="reader")
    fleet = FleetQueries(reader)
    audit = Audit(engine_for(sql, role="audit"))
    approvals = Approvals(engine_for(sql, role="app"), audit)
    retriever, problem = None, ""
    if search:
        try:
            retriever = _retriever(reader, app)
        except Exception as error:  # a missing model or store must not stop the app
            problem = f"policy search is off: {type(error).__name__}"
    llm = provider(app)
    toolbox = Toolbox(fleet, retriever, Weather(app.live_calls_enabled), load(), reader, approvals)
    return Services(
        Agent(llm, toolbox, audit),
        fleet,
        approvals,
        audit,
        engine_for(sql, role="auditor"),
        engine_for(sql, role="loader"),
        reader,
        llm,
        problem,
        retriever,
    )
