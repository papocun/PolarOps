"""Index a policy folder.

python -m polarops.index FOLDER [--build] [--allow-mass-delete]
                                [--store local|pinecone]
"""

import argparse
from pathlib import Path

from polarops.config import SqlSettings
from polarops.db import ROOT, engine_for
from polarops.index.live import BgeM3Embedder, LiveSettings, pinecone_store
from polarops.index.local_store import LocalStore
from polarops.index.ports import VectorStore
from polarops.index.sync import Indexer, IndexRefused

LOCAL_STORE = ROOT / "data" / "index"


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m polarops.index")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--build", action="store_true", help="build this profile and make it live")
    parser.add_argument("--allow-mass-delete", action="store_true")
    parser.add_argument("--store", choices=["local", "pinecone"], default="local")
    args = parser.parse_args()

    embedder = BgeM3Embedder()
    try:
        store: VectorStore
        if args.store == "pinecone":
            store = pinecone_store(LiveSettings())
        else:
            LOCAL_STORE.mkdir(parents=True, exist_ok=True)
            store = LocalStore(embedder.dimension, LOCAL_STORE / f"local-{embedder.dimension}.json")
        indexer = Indexer(engine_for(SqlSettings(), role="loader"), store, embedder)
        if args.build:
            report = indexer.build_profile()
        else:
            report = indexer.sync(args.folder, allow_mass_delete=args.allow_mass_delete)
    except (IndexRefused, RuntimeError) as error:
        print(f"refused: {error}")
        return 1
    except Exception as error:  # the store or model libraries raise their own types
        # Only the type: a message could carry a key or document text.
        print(f"failed: {type(error).__name__}; nothing served has changed, run it again")
        return 1
    print(
        f"published {len(report.published)}, unchanged {report.unchanged}, "
        f"withdrawn {len(report.withdrawn)}, pending {len(report.pending)}; "
        f"embedded {report.embedded}, upserted {report.upserted}, removed {report.removed}"
    )
    for problem in report.errors:
        print(f"error: {problem}")
    return 1 if report.errors or report.pending else 0


if __name__ == "__main__":
    raise SystemExit(main())
