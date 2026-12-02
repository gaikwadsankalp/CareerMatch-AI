# C2 database schema verification

Revision `0002_create_core_schema` follows `0001_enable_vector`. Each table has one primary key named `id`. In the table below, a question mark marks a nullable column. Every unmarked column is required. All timestamps are PostgreSQL `timestamptz`.

| Table | Columns |
|---|---|
| users | id UUID, api_key_hash TEXT, created_at timestamptz |
| jobs | id BIGSERIAL, source_id TEXT UNIQUE, title TEXT, company TEXT?, location TEXT?, work_type TEXT?, seniority TEXT?, salary_min NUMERIC?, salary_max NUMERIC?, description TEXT?, skills TEXT[]?, posted_at timestamptz?, is_active BOOLEAN, content_hash CHAR(64)?, embedded_hash CHAR(64)?, embedding_model TEXT?, embedding VECTOR(384)?, fts TSVECTOR GENERATED ALWAYS AS (…) STORED, updated_at timestamptz |
| preference_versions | id BIGSERIAL, user_id UUID → users.id, version INTEGER, prefs JSONB, created_at timestamptz, UNIQUE(user_id, version) |
| conversations | id UUID, user_id UUID → users.id, created_at timestamptz |
| messages | id BIGSERIAL, conversation_id UUID → conversations.id, role TEXT, content JSONB, created_at timestamptz |
| tool_calls | id BIGSERIAL, message_id BIGINT → messages.id, name TEXT, args JSONB, result_summary TEXT?, latency_ms INTEGER?, error TEXT? |
| match_events | id BIGSERIAL, user_id UUID → users.id, job_id BIGINT → jobs.id, query TEXT, rank INTEGER, score DOUBLE PRECISION, reason TEXT?, created_at timestamptz |
| feedback | id BIGSERIAL, match_event_id BIGINT → match_events.id, rating SMALLINT, note TEXT? |

## Defaults, constraints and assumptions

- PostgreSQL generates UUIDs with `gen_random_uuid()` for independently identifiable users and conversations. Sequence-backed 64-bit integers give the other tables compact, database-generated identifiers.
- All foreign keys use PostgreSQL's default `NO ACTION`. Deleting a referenced row requires resolving its dependents. The project owner explicitly approved required user and job references for match events. ORM relationships navigate from children to parents and have no delete cascade.
- Job source identifiers and titles are required. Optional metadata accommodates incomplete source records. A NULL skills array can distinguish missing data from an empty list. Unrestricted NUMERIC stores decimal salaries without assuming currency precision. Nullable hashes and vector metadata allow insertion before hashing or embedding. The schema specifies hash storage width without imposing a hashing algorithm.
- `created_at` and `updated_at` default to the transaction timestamp on insert. Writers can supply a new `updated_at` on update. New jobs default to active. No source posting date is inferred.
- JSONB preserves structured preferences, message content and tool arguments. Separate preference rows preserve distinct versions per user. Version allocation and payload validation belong to future services.
- Rank and latency are integers, score is double precision, and rating has only PostgreSQL's SMALLINT range. The C12 feedback service accepts ratings of -1 or 1 and permits one feedback row per match event; these application rules do not require a schema change. Optional summaries, errors, reasons and notes may be absent.
- The users table accepts a digest through `api_key_hash`. Credential processing is outside C2. As with other TEXT fields, the database cannot determine the semantic origin of a supplied string.

## Search fields and indexes

The stored expression is evaluated by PostgreSQL on insert and when its inputs change:

```sql
setweight(to_tsvector('english'::regconfig, coalesce(title, '')), 'A') ||
setweight(to_tsvector('english'::regconfig, coalesce(description, '')), 'B')
```

The two-argument form fixes the dictionary independently of session settings and supports immutable generated expressions. English stemming groups inflected words. The weights preserve which source supplied each term. English is a project assumption for this schema.

```sql
CREATE INDEX ix_jobs_fts ON public.jobs USING gin (fts);
CREATE INDEX ix_jobs_embedding ON public.jobs USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ix_jobs_filters ON public.jobs USING btree (is_active, work_type, location);
```

GIN maps terms to matching rows. HNSW searches a graph for approximate cosine neighbors. The ordered B-tree supports predicates on the leading filter columns. Primary keys and the two uniqueness constraints also have PostgreSQL-managed indexes. The fixed vector dimension of 384 is the approved storage contract. Producers must supply exactly that many coordinates.

## Migration and test isolation

SQLAlchemy maps Python objects to rows. Alembic records and applies ordered schema changes, including the database-generated field and native indexes. The migration owns its DDL independently of future model edits.

The round-trip fixture creates a fresh database from template0, applies C1, upgrades to C2, downgrades to C1 and upgrades again. It checks the table inventory at each transition and that pgvector survives the downgrade. Reversibility lets developers test or roll back the schema on a disposable copy. Downgrading C2 removes its tables and their data. The fixture drops only its own UUID-named database after closing test connections.

The planner test uses a separate database, 2,000 synthetic jobs, synthetic coordinates and fresh ANALYZE statistics. Reproduce the plans with `docker compose exec app pytest -s tests/integration/test_query_plans.py`. Plans depend on data, statistics and server settings. These checks measure neither retrieval quality nor production latency.

## Observed query plans

PostgreSQL 16.16 with pgvector 0.8.7 returned these `EXPLAIN (COSTS OFF)` plan lines. The ellipsis abbreviates the cosine query's literal vector, which contained one followed by 383 zeros.

```text
Full text
Bitmap Heap Scan on jobs
  Recheck Cond: (fts @@ '''botanist'''::tsquery)
  ->  Bitmap Index Scan on ix_jobs_fts
        Index Cond: (fts @@ '''botanist'''::tsquery)

Cosine
Limit
  ->  Index Scan using ix_jobs_embedding on jobs
        Order By: (embedding <=> '[1,0,…,0]'::vector)

Filters
Index Scan using ix_jobs_filters on jobs
  Index Cond: ((is_active = true) AND (work_type = 'remote'::text) AND (location = 'city-7'::text))
```

With ordinary planner settings, PostgreSQL used GIN to identify candidate heap rows for the rare term, walked HNSW in cosine-distance order for the five-neighbor limit, and applied all three equalities through the composite B-tree. Broader filters or smaller tables could make a sequential scan cheaper.

## Verification results

| Check | Observed result |
|---|---|
| C1 baseline | Two tests passed. Both services were healthy and the host received HTTP 200 from `/healthz`. |
| Test-first migration check | Reached C1 and failed on the missing C2 revision before implementation. |
| C1 → C2 → C1 → C2 in isolation | Passed. The downgrade left only `alembic_version` in public and retained the vector extension. Re-upgrade recreated all eight tables. |
| Development database | Forward upgrade reached `0002_create_core_schema (head)`. Catalog inspection returned the eight core tables, the Alembic version table and the three specified job indexes. |
| ORM metadata | `alembic check` reported no new upgrade operations. Integration tests compared reflected columns, nullability, types, primary keys and foreign keys to the mapping. |
| Full suite | `pytest -q -p no:cacheprovider` passed all 10 tests in 6.29 seconds in the container with workspace sources mounted. One existing Starlette TestClient deprecation warning remains. |
| Quality and cleanup | Ruff lint and formatting checks passed. The host health check returned HTTP 200, and the disposable database inventory was empty after the run. |

The approved Python dependency was pgvector 0.5.x (verified with 0.5.1). Its SQLAlchemy adapter round-trips lists of floats and registers the vector type for reflection. C2 creates storage and indexes only. The tests use synthetic values and do not assess model quality or production workload performance.
