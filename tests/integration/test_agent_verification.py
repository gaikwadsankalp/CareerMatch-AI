import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm_client import AgentError
from app.db.models import Job
from app.db.session import engine
from scripts.verify_agent import prepare_synthetic_corpus
from tests.embedding_fake import FakeClient


def test_synthetic_corpus_isolated(disposable_database, migrate_database):
    encoder = FakeClient()
    with pytest.raises(AgentError, match="disposable_database_required"):
        prepare_synthetic_corpus(engine, encoder)
    migrate_database(disposable_database, "upgrade", "head")
    context, count = prepare_synthetic_corpus(disposable_database, encoder)
    assert context.jobs_url == context.memory_url == disposable_database.url
    with Session(disposable_database) as session:
        rows = session.scalars(select(Job)).all()
        assert len(rows) == count >= 6
        assert all(
            r.source_id.startswith("c8-synthetic:")
            and r.embedded_hash == r.content_hash
            and r.embedding_model == encoder.model_id
            and len(r.embedding) == 384
            for r in rows
        )
        assert {"Full-time", "Contract"} <= {r.work_type for r in rows}
        assert (
            sum(r.salary_min >= 100000 and "Information Technology" in r.skills for r in rows) >= 2
        )
    with pytest.raises(AgentError, match="empty_database_required"):
        prepare_synthetic_corpus(disposable_database, encoder)
