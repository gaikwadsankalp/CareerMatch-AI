"""Print reproducible planner evidence with pytest -s on a disposable database."""

from sqlalchemy import text


def test_representative_plans(disposable_database, migrate_database):
    migrate_database(disposable_database, "upgrade", "head")
    with disposable_database.begin() as conn:
        # Synthetic coordinates exercise the index without computing embeddings.
        conn.exec_driver_sql("""
            INSERT INTO jobs (source_id, title, description, work_type, location, embedding)
            SELECT n::text, CASE WHEN n = 100 THEN 'botanist' ELSE 'engineer' END,
                   'sample', CASE WHEN mod(n, 4) = 0 THEN 'remote' ELSE 'onsite' END,
                   'city-' || mod(n, 53),
                   (ARRAY[n::real, 1.0::real] || array_fill(0::real, ARRAY[382]))::vector
            FROM generate_series(1, 2000) n
        """)
        conn.exec_driver_sql("ANALYZE jobs")
        queries = {
            "Full text": "SELECT id FROM jobs WHERE fts @@ to_tsquery('english','botanist')",
            "Cosine": (
                "SELECT id FROM jobs ORDER BY embedding <=> "
                "(ARRAY[1::real] || array_fill(0::real, ARRAY[383]))::vector LIMIT 5"
            ),
            "Filters": (
                "SELECT id FROM jobs WHERE is_active AND work_type='remote' AND location='city-7'"
            ),
        }
        for label, query in queries.items():
            plan = conn.scalars(text("EXPLAIN (COSTS OFF) " + query)).all()
            print(label, *plan, sep="\n")
            assert plan and conn.execute(text(query)).first() is not None
