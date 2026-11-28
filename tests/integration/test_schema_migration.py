from sqlalchemy import inspect, text

CORE_TABLES = {
    "users",
    "jobs",
    "preference_versions",
    "conversations",
    "messages",
    "tool_calls",
    "match_events",
    "feedback",
}


def test_round_trip_from_c1(disposable_database, migrate_database):
    database = disposable_database
    migrate_database(database, "upgrade", "0001_enable_vector")
    for attempt in range(2):
        migrate_database(database, "upgrade", "0002_create_core_schema")
        assert set(inspect(database).get_table_names()) == CORE_TABLES | {"alembic_version"}
        if attempt == 0:
            migrate_database(database, "downgrade", "0001_enable_vector")
            assert inspect(database).get_table_names() == ["alembic_version"]
            with database.connect() as conn:
                assert conn.scalar(
                    text("SELECT extversion FROM pg_extension WHERE extname='vector'")
                )
