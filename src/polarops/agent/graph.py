"""plan -> run tools -> plan ... -> synthesize. Bounded, audited, and checked before showing."""

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, TypedDict, cast

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from polarops.agent.llm import LLM, LLMError, QuotaExceeded
from polarops.agent.tools import TOOLS, Context, Toolbox, for_model
from polarops.approvals import ACTIONS
from polarops.audit import Audit, AuditError
from polarops.db import ROOT

MAX_PLANS = 4
MAX_TOOL_CALLS = 8
HISTORY = 4

PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["shipment", "fleet", "policy", "other"]},
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string", "enum": list(TOOLS)},
                    "shipment_id": {"type": "string"},
                    "query": {"type": "string"},
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "reason": {"type": "string"},
                },
                "required": ["tool"],
            },
        },
        "clarification": {"type": "string"},
    },
    "required": ["intent", "tool_calls", "clarification"],
}
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "answered": {"type": "boolean"},
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "evidence"],
            },
        },
        "missing": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "answered", "recommendations", "missing"],
}


def prompt(*names: str, version: int = 2) -> str:
    return "\n\n".join(
        (ROOT / "prompts" / f"{name}.v{version if name in ('intent', 'tool_selection') else 1}.md")
        .read_text(encoding="utf-8") for name in names
    )


@dataclass
class Answer:
    status: str  # ok, unverified, clarification, quota_exceeded, llm_unavailable, withheld
    summary: str
    recommendations: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    approvals: list[dict[str, str]] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""


class State(TypedDict, total=False):
    question: str
    request_id: str
    calls: list[dict[str, str]]
    trace: list[dict[str, Any]]
    plans: int
    clarification: str
    answer: dict[str, Any]
    history: list[dict[str, str]]
    failure: str


class Agent:
    def __init__(self, llm: LLM, toolbox: Toolbox, audit: Audit) -> None:
        self._llm = llm
        self._toolbox = toolbox
        self._audit = audit
        # Evidence lives per request, outside the checkpointed state.
        self._contexts: dict[str, Context] = {}
        graph = StateGraph(State)
        graph.add_node("plan", self._plan)
        graph.add_node("act", self._act)
        graph.add_node("synthesize", self._synthesize)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", self._route, ["act", "synthesize", END])
        graph.add_edge("act", "plan")
        graph.add_edge("synthesize", END)
        self._graph = graph.compile(checkpointer=InMemorySaver())

    def ask(self, session_id: str, question: str) -> Answer:
        request_id = str(uuid.uuid4())
        question = question.strip()[:2000]
        context = self._contexts[request_id] = Context(session_id)
        try:
            self._audit.record(session_id, request_id, "request", input=question)
            state = self._graph.invoke(
                {
                    "question": question,
                    "request_id": request_id,
                    "calls": [],
                    "trace": [],
                    "plans": 0,
                    "clarification": "",
                    "failure": "",
                    "answer": {},
                },
                {"configurable": {"thread_id": session_id}, "recursion_limit": 20},
            )
            answer = self._answer(cast(State, state), context)
            self._audit.record(
                session_id,
                request_id,
                "answer",
                output={"status": answer.status, "summary": answer.summary},
                rule_ids=[f["rule_id"] for f in answer.findings],
                chunk_ids=[e["chunk"] for e in answer.evidence if "chunk" in e],
            )
        except AuditError:
            return Answer(
                "withheld",
                "The answer is withheld because it could not be recorded in the audit log.",
                model=self._llm.name,
            )
        finally:
            del self._contexts[request_id]
        return answer

    def _answer(self, state: State, context: Context) -> Answer:
        if state.get("clarification"):
            return Answer("clarification", state["clarification"], model=self._llm.name)
        reply = state.get("answer", {})
        return Answer(
            reply.get("status", "llm_unavailable"),
            reply.get("summary", "No summary was produced. The collected evidence is below."),
            reply.get("recommendations", []),
            context.evidence,
            context.findings,
            [*context.gaps, *reply.get("missing", [])],
            context.approvals,
            state.get("trace", []),
            self._llm.name,
        )

    def _plan(self, state: State) -> State:
        context = self._contexts[state["request_id"]]
        content = json.dumps(
            {
                "question": state["question"],
                "earlier_turns": state.get("history", []),
                "results_so_far": state["trace"],
                "evidence": json.loads(for_model(context)),
            },
            ensure_ascii=False,
        )
        try:
            reply = self._llm.generate(
                prompt("agent_system", "intent", "query_interpretation", "tool_selection"),
                content,
                PLAN_SCHEMA,
            )
        except LLMError as error:
            context.gaps.append(str(error))
            failure = "quota_exceeded" if isinstance(error, QuotaExceeded) else "llm_unavailable"
            return {"calls": [], "plans": MAX_PLANS, "failure": failure}
        calls = [c for c in reply.get("tool_calls") or [] if isinstance(c, dict)]
        room = MAX_TOOL_CALLS - len(state["trace"])
        if len(calls) > room:
            context.gaps.append(f"stopped at the limit of {MAX_TOOL_CALLS} tool calls")
        clarification = str(reply.get("clarification") or "")
        if clarification:
            turn = {"question": state["question"], "answer": clarification}
            return {
                "calls": [], "plans": state["plans"] + 1, "clarification": clarification,
                "history": [*state.get("history", []), turn][-HISTORY:],
            }
        return {"calls": calls[:room], "plans": state["plans"] + 1, "clarification": clarification}

    def _route(self, state: State) -> str:
        if state.get("clarification"):
            return str(END)
        done = [(t["tool"], t["args"]) for t in state["trace"]]
        fresh = [c for c in state["calls"] if (c.get("tool"), _args(c)) not in done]
        return "act" if fresh and state["plans"] <= MAX_PLANS else "synthesize"

    def _act(self, state: State) -> State:
        context = self._contexts[state["request_id"]]
        trace = list(state["trace"])
        done = [(t["tool"], t["args"]) for t in trace]
        for call in state["calls"]:
            name, args = str(call.get("tool")), _args(call)
            if (name, args) in done:
                continue
            session, request = context.session_id, state["request_id"]
            # Recorded before it runs: no record, no call.
            self._audit.record(session, request, "tool_call", tool=name, input=args)
            result = self._toolbox.run(call, context)
            self._audit.record(session, request, "tool_result", tool=name, output=result)
            trace.append({"tool": name, "args": args, "result": result})
            done.append((name, args))
        return {"trace": trace}

    def _synthesize(self, state: State) -> State:
        context = self._contexts[state["request_id"]]
        reply: dict[str, Any]
        if not context.evidence:
            # A failed planning call must not read as a grounded answer.
            reply = {
                "status": state.get("failure") or "insufficient",
                "summary": "There is no evidence to answer this, so no conclusion is given.",
            }
        else:
            content = json.dumps(
                {"question": state["question"], "evidence": json.loads(for_model(context))},
                ensure_ascii=False,
            )
            try:
                reply = self._llm.generate(
                    prompt("agent_system", "synthesis", "recommendation"), content, ANSWER_SCHEMA
                )
                reply = checked(reply, {e["id"] for e in context.evidence})
            except QuotaExceeded as error:
                reply = {"status": "quota_exceeded", "summary": str(error)}
            except LLMError as error:
                reply = {"status": "llm_unavailable", "summary": str(error)}
        turn = {"question": state["question"], "answer": str(reply.get("summary", ""))[:500]}
        return {"answer": reply, "history": [*state.get("history", []), turn][-HISTORY:]}


def _args(call: dict[str, str]) -> dict[str, str]:
    return {k: str(v) for k, v in call.items() if k != "tool" and v}


def checked(reply: dict[str, Any], known: set[str]) -> dict[str, Any]:
    """An id that is not in the evidence is never shown as grounding."""
    summary = str(reply.get("summary", ""))
    groups = re.findall(r"\[([^\]]*)\]", summary)
    cited = {part.strip() for group in groups for part in group.split(",")}
    good = []
    dropped = 0
    for item in reply.get("recommendations") or []:
        ids = set(item.get("evidence") or [])
        if ids and ids <= known:
            good.append(item)
        else:
            dropped += 1
    missing = [str(m) for m in reply.get("missing") or []]
    if dropped:
        missing.append(f"{dropped} recommendation(s) without valid evidence were removed")
    status = "insufficient" if reply.get("answered") is False else "ok"
    if cited - known or (reply.get("answered") and not cited):
        status = "unverified"
        missing.append("the summary does not cite the collected evidence correctly")
    return {
        "status": status,
        "summary": summary,
        "recommendations": good,
        "missing": missing,
    }
