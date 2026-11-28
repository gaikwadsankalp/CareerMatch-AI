from sqlalchemy import Computed

from app.db.models import Job


def test_job_mapping():
    cols = Job.__table__.c
    assert cols.embedding.type.dim == 384
    assert all(cols[name].nullable for name in ("embedding", "embedded_hash", "embedding_model"))
    assert isinstance(cols.fts.server_default, Computed)
    assert cols.fts.computed.persisted
