from sqlalchemy import text

from app.db.session import SessionLocal


def test_migrated_database():
    with SessionLocal() as session:
        assert session.scalar(text("SELECT 1")) == 1
        assert session.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0002_create_core_schema"
        )
