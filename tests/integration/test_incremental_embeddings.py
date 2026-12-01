import csv
from io import StringIO

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import Job, MatchEvent, User
from app.services.embeddings import embed_jobs
from app.services.ingest import HEADERS, ingest
from tests.embedding_fake import FakeClient


def feed(db, entries, complete=False):
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=HEADERS)
    writer.writeheader()
    for job_id, title in entries:
        writer.writerow({"job_id": str(job_id), "title": title})
    stream.seek(0)
    return ingest(db, stream, expected_rows=len(entries) if complete else None)


def state(db):
    with Session(db) as session:
        return {
            j.title: (
                j.id,
                j.content_hash,
                j.embedded_hash,
                j.embedding_model,
                j.embedding,
                j.updated_at,
            )
            for j in session.scalars(select(Job))
        }


def test_incremental_lifecycle(disposable_database, migrate_database):
    db = disposable_database
    migrate_database(db, "upgrade", "head")
    feed(db, [(1, "One"), (2, "Two"), (3, "Three")], complete=True)
    fake = FakeClient()
    before = state(db)
    assert embed_jobs(db, fake, batch_size=2).embedded == 3
    initial = state(db)
    for title in fake.inputs:
        job_id, h, eh, model, v, stamp = initial[title]
        assert h == eh and model == fake.model_id and len(v) == 384
        assert (job_id, stamp) == (before[title][0], before[title][-1])
    assert fake.inputs == ["One", "Two", "Three"]
    fake.inputs.clear()
    assert embed_jobs(db, fake).eligible == 0 and fake.inputs == []
    assert initial == state(db)
    feed(db, [(2, "Second")])
    assert embed_jobs(db, fake).embedded == 1 and fake.inputs == ["Second"]
    after = state(db)
    assert after["One"] == initial["One"] and after["Three"] == initial["Three"]
    assert after["Second"][1] == after["Second"][2] != initial["Two"][2]
    other = FakeClient("fake-v2")
    assert embed_jobs(db, other).embedded == 3 and other.inputs == ["One", "Second", "Three"]
    with Session(db) as s:
        user = User(api_key_hash="fixture")
        s.add(user)
        s.flush()
        s.add(MatchEvent(user_id=user.id, job_id=initial["One"][0], query="x", rank=1, score=1))
        s.commit()
    feed(db, [(1, "One"), (2, "Second")], complete=True)
    with db.begin() as conn:
        conn.execute(update(Job).where(Job.title == "Three").values(embedding_model="earlier"))
        conn.execute(update(Job).where(Job.title == "One").values(embedded_hash=None))
        conn.execute(update(Job).where(Job.title == "Second").values(embedding=None))
    other.inputs.clear()
    assert embed_jobs(db, other, limit=1).embedded == 1
    assert embed_jobs(db, other).embedded == 1 and other.inputs == ["One", "Second"]
    assert state(db)["Three"][3] == "earlier"
    feed(db, [(3, "Third")])
    assert embed_jobs(db, other).embedded == 1 and other.inputs[-1] == "Third"
    with Session(db) as s:
        assert s.scalar(select(MatchEvent)).job.id == initial["One"][0]


def test_failure_and_race(disposable_database, migrate_database):
    db = disposable_database
    migrate_database(db, "upgrade", "head")
    feed(db, [(11, "Race")], complete=True)
    client = FakeClient()
    embed_jobs(db, client)
    saved = state(db)["Race"]
    feed(db, [(11, "Before")])
    client.embed = lambda texts: [[0.0] * 384]
    assert embed_jobs(db, client).failed == 1

    def fail(texts):
        raise RuntimeError("simulated")

    client.embed = fail
    assert embed_jobs(db, client).failed == 1
    assert state(db)["Before"][2:5] == saved[2:5]

    class Race(FakeClient):
        def embed(self, texts):
            feed(db, [(11, "After")])
            return super().embed(texts)

    race = Race()
    assert embed_jobs(db, race).deferred == 1
    assert race.inputs == ["Before"] and state(db)["After"][2:5] == saved[2:5]
    retry = FakeClient()
    assert embed_jobs(db, retry).embedded == 1 and retry.inputs == ["After"]
    assert state(db)["After"][1] == state(db)["After"][2]


def test_update_simulation_counts():
    from scripts.simulate_updates import simulate
    from scripts.verify_agent import disposable_identity_database

    with disposable_identity_database() as scratch:
        report = simulate(scratch, FakeClient())
        assert report["initial"]["inserted"] == report["initial"]["embedded"] == 6
        assert report["identical"]["unchanged"] == 6 and report["identical"]["embedded"] == 0
        assert report["changed"]["updated"] == 2 and report["changed"]["deactivated"] == 1
        assert report["failed_batch"]["failed"] == 2 and report["failed_batch"]["embedded"] == 0
        assert report["recovery"]["embedded"] == 2 and report["recovery"]["semantic_matches"] == 5
        with pytest.raises(ValueError, match="empty disposable"):
            simulate(scratch, FakeClient())
