from uuid import UUID, uuid4

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    Base,
    Conversation,
    Feedback,
    Job,
    MatchEvent,
    Message,
    PreferenceVersion,
    ToolCall,
    User,
)


@pytest.fixture(scope="module")
def database(disposable_database, migrate_database):
    migrate_database(disposable_database, "upgrade", "head")
    return disposable_database


@pytest.fixture
def session(database):
    with database.connect() as conn, conn.begin() as tx:
        with Session(conn, join_transaction_mode="create_savepoint") as s:
            yield s
        tx.rollback()


def test_catalog(database):
    inspector = inspect(database)
    for table in Base.metadata.sorted_tables:
        assert inspector.get_pk_constraint(table.name)["constrained_columns"] == ["id"]
        expected = {(fk.parent.name, fk.column.table.name) for fk in table.foreign_keys}
        assert {
            (fk["constrained_columns"][0], fk["referred_table"])
            for fk in inspector.get_foreign_keys(table.name)
        } == expected
        columns = inspector.get_columns(table.name)
        assert [col["name"] for col in columns] == list(table.c.keys())
        for col in columns:
            mapped = table.c[col["name"]]
            assert str(col["type"].compile(dialect=database.dialect)) == str(
                mapped.type.compile(dialect=database.dialect)
            )
            assert col["nullable"] == mapped.nullable


def test_jobs(session):
    job = Job(source_id="j", title="Engineer", skills=["SQL"], content_hash="a" * 64)
    session.add(job)
    session.flush()
    session.refresh(job)
    assert job.embedding is job.embedding_model is job.embedded_hash is None
    assert job.skills == ["SQL"] and job.content_hash == "a" * 64
    job.embedding = [0.5] * 384
    job.embedded_hash = job.content_hash
    job.embedding_model = "fixture"
    session.flush()
    session.refresh(job)
    assert list(job.embedding) == [0.5] * 384
    assert job.embedded_hash == "a" * 64 and job.embedding_model == "fixture"
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(Job(source_id="j", title="Duplicate"))
        session.flush()
    with pytest.raises(DBAPIError), session.begin_nested():
        session.execute(text("UPDATE jobs SET embedding = '[1,2]'"))


def test_user_history(session):
    user = User(api_key_hash="test-digest")
    job = Job(source_id="event-job", title="Engineer")
    session.add_all([user, job])
    session.flush()
    assert isinstance(user.id, UUID)
    for version in [1, 2]:
        session.add(PreferenceVersion(user_id=user.id, version=version, prefs={"skills": ["SQL"]}))
    conv = Conversation(user_id=user.id)
    event = MatchEvent(user_id=user.id, job_id=job.id, query="SQL", rank=1, score=0.5)
    session.add_all([conv, event])
    session.flush()
    msg = Message(conversation_id=conv.id, role="user", content={"text": "hello"})
    session.add(msg)
    session.flush()
    call = ToolCall(message_id=msg.id, name="example", args={"limit": 1})
    fb = Feedback(match_event_id=event.id, rating=1)
    session.add_all([call, fb])
    session.flush()
    session.expire_all()
    assert msg.content == {"text": "hello"} and call.args == {"limit": 1}
    assert fb.match_event_id == event.id
    assert event.user.id == user.id and event.job.id == job.id
    assert session.query(PreferenceVersion).count() == 2
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(PreferenceVersion(user_id=user.id, version=1, prefs={}))
        session.flush()
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(Conversation(user_id=uuid4()))
        session.flush()


def test_generated_fts(session):
    job = Job(source_id="fts", title="Cats", description="Dogs")
    session.add(job)

    def vector():
        session.flush()
        session.refresh(job)
        return job.fts

    assert vector() == "'cat':1A 'dog':2B"
    job.title = "Trees"
    assert vector() == "'dog':2B 'tree':1A"
    job.description = "Lakes"
    assert vector() == "'lake':2B 'tree':1A"
    job.description = None
    assert vector() == "'tree':1A"


def test_job_indexes(session):
    definitions = dict(
        session.execute(
            text(
                "SELECT indexname,indexdef FROM pg_indexes "
                "WHERE schemaname='public' AND tablename='jobs'"
            )
        ).all()
    )
    for name, clause in {
        "ix_jobs_fts": "USING gin (fts)",
        "ix_jobs_embedding": "USING hnsw (embedding vector_cosine_ops)",
        "ix_jobs_filters": "USING btree (is_active, work_type, location)",
    }.items():
        assert clause in definitions[name]
