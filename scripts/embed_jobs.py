"""Run with python -m scripts.embed_jobs inside the development image."""

import argparse
import json
import sys
from dataclasses import asdict
from time import perf_counter

from sqlalchemy.exc import SQLAlchemyError

from app.db.session import engine
from app.services.embeddings import LocalEmbeddingClient, embed_jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.batch_size < 1 or (args.limit is not None and args.limit < 1):
        parser.error("batch size and job limit must be positive")
    start = perf_counter()
    client = LocalEmbeddingClient()
    try:
        stats = embed_jobs(
            engine,
            client,
            batch_size=args.batch_size,
            limit=args.limit,
            progress=lambda stats: print(json.dumps(asdict(stats)), flush=True),
        )
    except SQLAlchemyError as exc:
        print(
            f"Database operation failed ({type(exc).__name__}). Check connectivity and migration.",
            file=sys.stderr,
        )
        return 1
    print(
        json.dumps(
            {
                **asdict(stats),
                "model": client.model_id,
                "elapsed_seconds": perf_counter() - start,
                "cache_seconds": client.cache_seconds,
                "load_seconds": client.load_seconds,
                "inference_seconds": client.inference_seconds,
            }
        )
    )
    return int(stats.failed_batches > 0)


if __name__ == "__main__":
    sys.exit(main())
