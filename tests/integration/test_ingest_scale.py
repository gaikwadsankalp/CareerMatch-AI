"""Set C3_SAMPLE to the prepared real v13 CSV to run the acceptance scenario."""

import csv
import os
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

import pytest
from sqlalchemy import select

from app.db.models import Job
from app.services.ingest import ingest
from scripts.load_jobs import open_input


@pytest.mark.skipif(not os.environ.get("C3_SAMPLE"), reason="requires local Kaggle v13 sample")
def test_real_sample(disposable_database, migrate_database, tmp_path):
    db = disposable_database
    migrate_database(db, "upgrade", "head")
    sample = Path(os.environ["C3_SAMPLE"])
    checksum = "dbbbf990d5590300993baa6bdb455ee6b2f41313538fa2b8b5ca3793be1ffb23"

    def load(path, digest=None):
        start = perf_counter()
        with open_input(path, digest) as stream:
            stats = ingest(db, stream, expected_rows=20000)
        print(asdict(stats), f"elapsed={perf_counter() - start:.3f}s")
        assert stats.valid == stats.rows_read == 20000 and stats.rejected == 0
        assert stats.deactivated == stats.reactivated == 0
        return stats.inserted, stats.updated, stats.unchanged

    def snapshot():
        with db.connect() as conn:
            return {
                row.source_id: row
                for row in conn.execute(
                    select(
                        Job.source_id,
                        Job.id,
                        Job.content_hash,
                        Job.updated_at,
                        Job.title,
                        Job.is_active,
                    )
                )
            }

    assert not snapshot()
    assert load(sample, checksum) == (20000, 0, 0)
    first = snapshot()
    assert len(first) == 20000 and all(row.is_active for row in first.values())
    assert load(sample) == (0, 0, 20000)
    assert snapshot() == first
    modified = tmp_path / "modified.csv"
    changed = set()
    with (
        sample.open(encoding="utf-8", newline="") as src,
        modified.open("w", encoding="utf-8", newline="") as dst,
    ):
        reader = csv.DictReader(src)
        writer = csv.DictWriter(dst, fieldnames=reader.fieldnames)
        writer.writeheader()
        for i, row in enumerate(reader):
            if i < 100:
                row["title"] += " [C3 verification]"
                changed.add(row["job_id"])
            writer.writerow(row)
    assert load(modified) == (0, 100, 19900)
    last = snapshot()
    assert last.keys() == first.keys()
    for key, prev in first.items():
        after = last[key]
        if key.rsplit(":", 1)[1] in changed:
            assert after.id == prev.id and after.is_active
            assert after.updated_at > prev.updated_at and after.content_hash != prev.content_hash
            assert after.title == prev.title + " [C3 verification]"
        else:
            assert after == prev
