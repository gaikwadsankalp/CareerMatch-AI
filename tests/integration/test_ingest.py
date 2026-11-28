import csv
from io import StringIO

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Job, MatchEvent, User
from app.services.ingest import HEADERS, InvalidInput, ingest


def test_snapshot_lifecycle(disposable_database, migrate_database):
    db = disposable_database
    migrate_database(db, "upgrade", "head")

    def load(*titles, expected=None):
        buf = StringIO(newline="")
        w = csv.DictWriter(buf, fieldnames=HEADERS)
        w.writeheader()
        for i, title in enumerate(titles, 1):
            w.writerow({"job_id": str(i), "title": title})
        buf.seek(0)
        stats = ingest(db, buf, expected_rows=expected)
        print(stats)
        return stats

    assert load("First", "Second", expected=2).inserted == 2
    with Session(db) as s:
        first, second = s.scalars(select(Job).order_by(Job.id)).all()
        ids = first.id, second.id
        stamp = first.updated_at
        digest = first.content_hash
        first.embedded_hash, first.embedding_model, first.embedding = digest, "fixture", [1.0] * 384
        user = User(api_key_hash="fixture")
        s.add_all([user, Job(source_id="outside", title="Unmanaged")])
        s.flush()
        s.add(MatchEvent(user_id=user.id, job_id=second.id, query="x", rank=1, score=1))
        s.commit()
    assert load("First", "Second").unchanged == 2
    with Session(db) as s:
        assert s.get(Job, ids[0]).updated_at == stamp
    assert load("Changed").updated == 1
    for titles, count in [(("Other", ""), 2), ((), 0), (("Other",), 2)]:
        with pytest.raises(InvalidInput):
            load(*titles, expected=count)
    with Session(db) as s:
        first = s.get(Job, ids[0])
        assert first.title == "Changed" and "chang" in first.fts
        assert first.embedded_hash == digest != first.content_hash
        assert list(first.embedding) == [1.0] * 384 and first.embedding_model == "fixture"
        assert s.get(Job, ids[1]).is_active
    assert load("Changed", expected=1).deactivated == 1
    with Session(db) as s:
        assert not s.get(Job, ids[1]).is_active
        assert s.scalar(select(Job.is_active).where(Job.source_id == "outside"))
    assert load("Changed", "Second").reactivated == 1
    with Session(db) as s:
        assert s.scalar(select(MatchEvent)).job.id == ids[1]
        assert s.get(Job, ids[1]).is_active
    # Force the final deactivation to fail after a content update in the same transaction.
    with db.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE jobs ADD CHECK (is_active)")
    with pytest.raises(IntegrityError):
        load("Must roll back", expected=1)
    with Session(db) as s:
        assert s.get(Job, ids[0]).title == "Changed"
        assert s.get(Job, ids[1]).is_active
