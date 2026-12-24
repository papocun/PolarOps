"""python -m polarops.agent "Is SHP-0001 within its temperature limits?" """

import sys
import uuid

from polarops.agent import build


def main() -> None:
    question = " ".join(sys.argv[1:]).strip()
    if not question:
        sys.exit('give a question, for example: python -m polarops.agent "Status of SHP-0001?"')
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    answer = build().agent.ask(f"cli-{uuid.uuid4().hex[:8]}", question)
    print(f"[{answer.status}] {answer.model}\n{answer.summary}")
    for item in answer.evidence:
        print(f"  {item['id']}: {item.get('citation') or item['text']}")
    for item in answer.recommendations:
        print(f"  recommend (needs approval): {item['text']} {item['evidence']}")
    for gap in answer.missing:
        print(f"  missing: {gap}")


if __name__ == "__main__":
    main()
