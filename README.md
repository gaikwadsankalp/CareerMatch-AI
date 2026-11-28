# CareerMatch AI

C1 provides the development API, its liveness endpoint, and a PostgreSQL database with a versioned pgvector baseline. The stack uses Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, PostgreSQL 16, pytest and Ruff.

C2 adds eight tables and SQLAlchemy models for users, jobs, preference versions, conversations, messages, tool calls, match events and feedback. PostgreSQL stores 384-component vectors through pgvector. HNSW supports approximate nearest-neighbor searches by cosine distance. PostgreSQL also generates a weighted English TSVECTOR from the title and description of each job. A GIN index supports matching its terms, and a composite B-tree supports structured job filters. [Schema definitions and verification](docs/schema-verification.md)

## Start with Docker Compose

Install Git and Docker with Compose and start the Linux container engine. Run these PowerShell commands from the repository root. Copy the example on first setup only.

```powershell
Copy-Item .env.example .env
docker compose up --build -d --wait
docker compose ps
curl.exe -i http://localhost:8000/healthz
```

A healthy API returns HTTP 200 and `{"status":"ok"}`. Compose waits for PostgreSQL to accept connections, then runs the migration before starting Uvicorn. Both published ports bind to the local machine. Rebuild after source changes. Use `docker compose down` to stop the stack and retain the named database volume.

## Configuration

Compose reads the local `.env`. Set `APP_ENV` for the application environment and `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD` for the development database. PostgreSQL uses these values to initialize a fresh volume. Changing the file later does not rotate an existing database password.

Inside Compose, the app builds its connection URL using the service name `db` at port 5432. A host process connects to `localhost:5432` through Docker's published port. For host execution, an explicit `DATABASE_URL` overrides the component settings. The example includes the URL syntax. Keep personal settings and credentials in the ignored `.env`.

## Verify the running stack

```powershell
docker compose exec app alembic upgrade head
docker compose exec app alembic current
docker compose exec app pytest
docker compose exec app ruff check .
docker compose exec app ruff format --check .
```

To inspect the current schema and rerun the database checks:

```powershell
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dt" -c "\d+ jobs"'
docker compose exec app pytest tests/integration
docker compose exec app pytest -s tests/integration/test_query_plans.py
```

The connectivity test reads the current development revision. Migration round trips, writes and query-plan checks use newly created disposable databases on the development PostgreSQL server. The integration test role needs permission to create databases. The unit tests run independently of PostgreSQL.

## Run the API on the host

Install Python 3.12 for this workflow. With the Compose app stopped, run the database alone. From a PowerShell session using the supplied development settings:

```powershell
docker compose stop app
docker compose up -d --wait db
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
$env:DATABASE_URL = 'postgresql+psycopg://careermatch:local-development-only@localhost:5432/careermatch'
$env:APP_ENV = 'development'
alembic upgrade head
alembic current
pytest
ruff check .
ruff format --check .
uvicorn app.main:app --reload
```

Set the shell variables to match your own database if you customized the example. Host processes read their environment directly. Use `pytest tests/unit` for the isolated health test and `ruff format .` to format the working tree.

Uvicorn serves the FastAPI application. Psycopg provides the PostgreSQL driver, with binary wheels for local setup. HTTPX supplies the HTTP client used by FastAPI's TestClient.
