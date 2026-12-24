"""Operator commands.

python -m polarops.ingest load FEED FILE --source-system NAME
python -m polarops.ingest quarantine
python -m polarops.ingest resolve ID dismiss|replace
"""

import argparse
import sys
from pathlib import Path

from polarops.config import SqlSettings
from polarops.db import engine_for
from polarops.ingest import CsvSource, ingest, resolve
from polarops.ingest.records import FEEDS
from polarops.ingest.sql import SqlStore
from polarops.ingest.store import StoreError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="polarops.ingest")
    commands = parser.add_subparsers(dest="command", required=True)
    load = commands.add_parser("load")
    load.add_argument("feed", choices=sorted(FEEDS))
    load.add_argument("file", type=Path)
    load.add_argument("--source-system", required=True)
    commands.add_parser("quarantine")
    decide = commands.add_parser("resolve")
    decide.add_argument("id", type=int)
    decide.add_argument("decision", choices=["dismiss", "replace"])
    args = parser.parse_args(argv)

    # Loading runs as the loader. Resolving may rewrite telemetry, which only the admin can.
    role = "admin" if args.command == "resolve" else "loader"
    try:
        store = SqlStore(engine_for(SqlSettings(), role=role))
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    try:
        if args.command == "load":
            report = ingest(CsvSource(args.file, args.feed, args.source_system), store)
            print(f"manifest {report.manifest_id}: {report.status} {report.counts.as_dict()}")
            return 0 if report.status == "complete" else 1
        if args.command == "resolve":
            resolve(store, args.id, args.decision)
            return 0
        for entry in store.quarantined():
            if not entry.resolution:
                print(f"{entry.quarantine_id}\t{entry.kind}\t{entry.feed}\t{entry.reason}")
        return 0
    except (StoreError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
