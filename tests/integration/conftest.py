import os
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from app.db.session import engine


@pytest.fixture(scope="module")
def disposable_database():
    """Only drop a database that this fixture successfully created."""
    name = f"careermatch_test_{uuid4().hex}"
    url = engine.url.set(database=name)
    test_engine = create_engine(url)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as admin:
        admin.exec_driver_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
        try:
            yield test_engine
        finally:
            test_engine.dispose()
            admin.exec_driver_sql(f'DROP DATABASE "{name}"')


def migrate(database, direction, revision):
    env = dict(os.environ, DATABASE_URL=database.url.render_as_string(hide_password=False))
    subprocess.run([sys.executable, "-m", "alembic", direction, revision], env=env, check=True)


@pytest.fixture(scope="module")
def migrate_database():
    return migrate
