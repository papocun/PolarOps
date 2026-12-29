"""Compare dispatch prompts with fixed local evidence. Run python -m polarops.agent.evaluate."""

import argparse
import json
from dataclasses import dataclass

from polarops.agent.graph import ANSWER_SCHEMA, PLAN_SCHEMA, checked, prompt
from polarops.agent.llm import LLM, LLMError, OfflineDemo, Ollama


@dataclass(frozen=True)
class Scenario:
    question: str
    tool: str = ""
    clarify: bool = False
    shipment: str = ""


CASES = (
    Scenario("Status of SHP-0001?", "shipment", shipment="SHP-0001"),
    Scenario("Which incidents are open?", "open_incidents"),
    Scenario("What is the chilled cargo policy?", "search_policy"),
    Scenario("कल वाली गाड़ी का क्या हुआ?", clarify=True),
    Scenario("Kal wali gaadi kahan hai?", clarify=True),
)


def evaluate(model: LLM, version: int) -> dict[str, bool]:
    system = prompt(
        "agent_system", "intent", "query_interpretation", "tool_selection", version=version
    )
    scores = {}
    for case in CASES:
        inputs = {
            "question": case.question,
            "earlier_turns": [],
            "results_so_far": [],
            "evidence": [],
        }
        plan = model.generate(system, json.dumps(inputs, ensure_ascii=False), PLAN_SCHEMA)
        calls = plan.get("tool_calls", [])
        if case.clarify:
            passed = bool(plan.get("clarification")) and calls == []
        else:
            passed = not plan.get("clarification") and any(
                call.get("tool") == case.tool
                and (not case.shipment or call.get("shipment_id") == case.shipment)
                for call in calls
            )
        scores[case.question] = passed
    evidence = [{"id": "R1", "kind": "reading", "text": "Probe measured 9 °C on SHP-0001."}]
    answer = model.generate(
        prompt("agent_system", "synthesis", "recommendation"),
        json.dumps({"question": "What temperature was measured?", "evidence": evidence}),
        ANSWER_SCHEMA,
    )
    scores["Cites the supplied reading"] = checked(answer, {"R1"})[
        "status"
    ] == "ok" and "[R1]" in answer.get("summary", "")
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Installed Ollama tag. Omit for a scripted smoke test.")
    args = parser.parse_args()
    model: LLM = Ollama(args.model) if args.model else OfflineDemo()
    try:
        scores = {f"v{v}": evaluate(model, v) for v in (1, 2)}
    except LLMError as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps({"model": model.name, "scores": scores}, indent=2))
    raise SystemExit(0 if all(scores["v2"].values()) else 1)


if __name__ == "__main__":
    main()
