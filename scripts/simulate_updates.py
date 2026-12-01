"""Run the incremental ingestion lifecycle in a new, disposable synthetic database."""

import csv
import json
import os
import re
from dataclasses import asdict
from io import StringIO

from sqlalchemy import Text, func, select
from sqlalchemy.orm import Session

from app.db.models import Job
from app.schemas.search import SearchFilters
from app.services.embeddings import LocalEmbeddingClient, embed_jobs
from app.services.ingest import HEADERS, PREFIX, ingest
from app.services.retrieval import vector_search
from scripts.synthetic_jobs import POSTINGS
from scripts.verify_agent import disposable_identity_database


def ingest_snapshot(database, rows):
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    stream.seek(0)
    return asdict(ingest(database, stream, expected_rows=len(rows)))


def vectors(database):
    with database.connect() as conn:
        return {
            source: (stamp, model, vector)
            for source, stamp, model, vector in conn.execute(
                select(
                    Job.source_id, Job.embedded_hash, Job.embedding_model, Job.embedding.cast(Text)
                )
            )
        }


def semantic_ids(database, encoder):
    with Session(database) as session:
        return {
            row["source_id"]
            for row in vector_search(session, "software engineer", SearchFilters(), encoder)
        }


class InterruptedEncoder:
    def __init__(self, client):
        self.model_id, self.dimension = client.model_id, client.dimension

    def embed(self, texts):
        raise RuntimeError("controlled encoder interruption")


def require(ok, stage):
    if not ok:
        raise RuntimeError("Simulation invariant failed at " + stage)


def simulate(database, encoder):
    with database.connect() as conn:
        name = conn.scalar(select(func.current_database()))
        if (
            name != database.url.database
            or not re.fullmatch(r"careermatch_test_[0-9a-f]{32}", name)
            or conn.scalar(select(func.count()).select_from(Job))
        ):
            raise ValueError("simulation requires an empty disposable database")

    rows = [
        {
            "job_id": str(i),
            "title": p.title,
            "company_name": p.company,
            "description": p.description,
            "location": p.location,
            "formatted_work_type": p.work_type,
            "skills_json": json.dumps(p.skills),
        }
        for i, p in enumerate(POSTINGS[:6], 1)
    ]
    all_ids = {PREFIX + r["job_id"] for r in rows}
    initial = ingest_snapshot(database, rows)
    initial["embedded"] = embed_jobs(database, encoder).embedded
    require(
        initial["inserted"] == initial["embedded"] == len(rows)
        and semantic_ids(database, encoder) == all_ids,
        "initial load",
    )

    saved = vectors(database)
    identical = ingest_snapshot(database, rows)
    noop = embed_jobs(database, encoder)
    identical["embedded"] = noop.embedded
    require(
        identical["unchanged"] == len(rows) and noop.eligible == 0 and vectors(database) == saved,
        "identical load",
    )

    removed = PREFIX + rows.pop()["job_id"]
    amended = {PREFIX + rows[i]["job_id"] for i in (0, 2)}
    for i in (0, 2):
        rows[i]["description"] += " Document the new integration tests for the release."
    changed = ingest_snapshot(database, rows)
    available = semantic_ids(database, encoder)
    changed["semantic_matches"] = len(available)
    require(
        changed["updated"] == len(amended)
        and changed["deactivated"] == 1
        and available == all_ids - amended - {removed},
        "stale and inactive exclusion",
    )

    failed = embed_jobs(database, InterruptedEncoder(encoder))
    require(
        failed.failed == len(amended)
        and failed.embedded == 0
        and vectors(database) == saved
        and semantic_ids(database, encoder) == available,
        "failed batch",
    )

    recovered = embed_jobs(database, encoder)
    after = vectors(database)
    restored = semantic_ids(database, encoder)
    require(
        recovered.embedded == recovered.eligible == len(amended)
        and recovered.failed == 0
        and {k for k in saved if after[k] != saved[k]} == amended
        and restored == all_ids - {removed}
        and embed_jobs(database, encoder).eligible == 0,
        "recovery",
    )
    return {
        "initial": initial,
        "identical": identical,
        "changed": changed,
        "failed_batch": asdict(failed),
        "recovery": {**asdict(recovered), "semantic_matches": len(restored)},
    }


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    with disposable_identity_database() as scratch:
        result = simulate(scratch, LocalEmbeddingClient())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
