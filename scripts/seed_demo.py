"""Seed the dedicated local demonstration database with eight original fictional postings."""

import hashlib
import json

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.models import Job
from app.db.session import engine
from app.services.embeddings import LocalEmbeddingClient, embed_jobs
from scripts.synthetic_jobs import POSTINGS


def main():
    expected = {f"demo:{i}": row._asdict() for i, row in enumerate(POSTINGS, 1)}
    with Session(engine) as session, session.begin():
        if session.scalar(select(func.current_database())) != "careermatch_demo":
            raise SystemExit("Seed requires the dedicated careermatch_demo database.")
        session.execute(text("LOCK TABLE jobs IN SHARE ROW EXCLUSIVE MODE"))
        existing = dict(session.execute(select(Job.source_id, Job.content_hash)).all())
        if existing.keys() - expected.keys():
            raise SystemExit("Unrecognized corpus; seed stopped.")
        for source, fields in expected.items():
            digest = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
            if source in existing:
                if existing[source] != digest:
                    raise SystemExit("Unexpected fixture version; seed stopped.")
            else:
                session.add(Job(source_id=source, content_hash=digest, **fields))
    stats = embed_jobs(engine, LocalEmbeddingClient())
    if stats.failed or stats.deferred:
        raise SystemExit("Embedding incomplete. Check the pinned model cache and rerun.")
    print(
        json.dumps(
            {
                "fictional_postings": len(expected),
                "inserted": len(expected) - len(existing),
                "embedded": stats.embedded,
            }
        )
    )


if __name__ == "__main__":
    main()
