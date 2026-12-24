"""python -m polarops.incidents: evaluate new telemetry against the rules."""

from polarops.config import SqlSettings
from polarops.db import engine_for
from polarops.incidents import detect
from polarops.rules import load


def main() -> None:
    settings = SqlSettings()
    report = detect(
        engine_for(settings, role="loader"), engine_for(settings, role="reader"), load()
    )
    print(f"evaluated {report.evaluated}, opened {report.opened}, closed {report.closed}")


if __name__ == "__main__":
    main()
