# CareerMatch AI

CareerMatch AI is a personalized job-search project. C1 establishes its backend development environment.

Use Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, PostgreSQL with pgvector, Docker Compose, pytest and Ruff. Keep the HTTP application and configuration in `app/`, SQLAlchemy sessions in `app/db/`, migrations in `app/migrations/`, and tests in `tests/unit/` and `tests/integration/`.

Implement one approved task at a time. Obtain approval for architectural changes or new dependencies. Write tests first for core logic. Keep later-phase features out of the current task. Never commit secrets, simulate completed functionality or fabricate test results. Make one meaningful local Git commit per completed task after verification.

Keep each development task in one meaningful commit. Run all relevant tests and review the complete Git diff before committing. Verify that credentials, private configuration and generated artifacts are excluded. Never print credentials or expose secrets. Push successful commits to the configured private GitHub repository and verify that the remote branch hash matches the local commit. Never force-push or modify repository visibility.

From the repository root in PowerShell:

```powershell
Copy-Item .env.example .env
docker compose up --build -d --wait
docker compose exec app alembic upgrade head
docker compose exec app alembic current
docker compose exec app pytest
docker compose exec app ruff check .
docker compose exec app ruff format --check .
```

For host development and formatting the working tree with `ruff format .`, follow README.md.
