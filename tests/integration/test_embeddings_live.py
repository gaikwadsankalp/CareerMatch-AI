"""Opt in with C4_LIVE=1 and C3_SAMPLE pointing at the approved CSV."""

import csv
import math
import os
from io import StringIO
from itertools import islice

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Job
from app.services.embeddings import LocalEmbeddingClient, embed_jobs
from app.services.ingest import HEADERS, ingest


@pytest.mark.skipif(os.getenv("C4_LIVE") != "1", reason="requires pinned local model and C3 sample")
def test_real_cpu_embeddings(disposable_database, migrate_database):
    import resource

    db = disposable_database
    migrate_database(db, "upgrade", "head")
    buf = StringIO()
    writer = csv.DictWriter(buf, fieldnames=HEADERS)
    writer.writeheader()
    with open(os.environ["C3_SAMPLE"], encoding="utf-8", newline="") as stream:
        writer.writerows(islice(csv.DictReader(stream), 3))
    buf.seek(0)
    assert ingest(db, buf).inserted == 3
    client = LocalEmbeddingClient()
    stats = embed_jobs(db, client, batch_size=2, limit=3)
    assert stats.embedded == stats.eligible == 3, stats
    with Session(db) as session:
        for row in session.scalars(select(Job)):
            assert row.content_hash == row.embedded_hash and row.embedding_model == client.model_id
            assert len(row.embedding) == 384 and math.isclose(
                math.hypot(*row.embedding), 1, abs_tol=1e-5
            )
            assert all(math.isfinite(v) for v in row.embedding)
    repeat = LocalEmbeddingClient()
    assert embed_jobs(db, repeat).eligible == 0 and repeat.inference_seconds == 0
    print(
        f"jobs=3 batches=2 repeat_inputs=0 max_tokens={client.load().max_seq_length} "
        f"cache_seconds={client.cache_seconds:.3f} load_seconds={client.load_seconds:.3f} "
        f"inference_seconds={client.inference_seconds:.3f} "
        f"peak_process_rss_kib={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}"
    )
