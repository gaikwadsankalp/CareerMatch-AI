"""Run from the project root with python -m scripts.load_jobs."""

import argparse
import hashlib
import json
import shutil
import sys
from contextlib import contextmanager
from dataclasses import asdict
from io import TextIOWrapper
from pathlib import Path
from tempfile import TemporaryFile
from time import perf_counter

from sqlalchemy.exc import SQLAlchemyError

from app.db.session import engine
from app.services.ingest import InvalidInput, ingest


@contextmanager
def open_input(path, checksum):
    if checksum is None:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield stream
        return
    # Validate and parse the same bytes even if the source file changes during a run.
    with TemporaryFile() as snapshot:
        with path.open("rb") as source:
            shutil.copyfileobj(source, snapshot)
        snapshot.seek(0)
        if hashlib.file_digest(snapshot, "sha256").hexdigest() != checksum.lower():
            raise InvalidInput("complete snapshot SHA-256 mismatch")
        snapshot.seek(0)
        with TextIOWrapper(snapshot, encoding="utf-8-sig", newline="") as stream:
            yield stream


def main():
    parser = argparse.ArgumentParser(description="Import the prepared Kaggle LinkedIn jobs CSV")
    parser.add_argument("csv", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--partial", action="store_true", help="leave absent jobs unchanged (default)"
    )
    mode.add_argument(
        "--complete-snapshot",
        type=int,
        metavar="EXPECTED_ROWS",
        help="confirm complete managed sample and independently known row count",
    )
    parser.add_argument("--sha256", help="trusted whole-file digest for a complete snapshot")
    args = parser.parse_args()
    if (args.complete_snapshot is None) != (args.sha256 is None):
        parser.error("--complete-snapshot and --sha256 must be supplied together")
    start = perf_counter()
    try:
        with open_input(args.csv, args.sha256) as stream:
            stats = ingest(engine, stream, expected_rows=args.complete_snapshot)
    except (InvalidInput, OSError, UnicodeError, SQLAlchemyError) as exc:
        reason = str(exc) if isinstance(exc, InvalidInput) else type(exc).__name__
        print(
            f"Import aborted, zero committed changes: {reason}; "
            f"elapsed={perf_counter() - start:.3f}s",
            file=sys.stderr,
        )
        return 1
    print(json.dumps({**asdict(stats), "elapsed_seconds": round(perf_counter() - start, 3)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
