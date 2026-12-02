# CareerMatch AI

**A personalized job-search agent with PostgreSQL hybrid retrieval, evidence-backed ranking and persistent preferences.**

CareerMatch AI searches a local snapshot of historical LinkedIn job postings. They may be old and are **not verified current vacancies**. Redistribution and external processing rights for employer descriptions remain unresolved. A clean local demo uses eight original fictional postings in a dedicated database.

## Capabilities

- PostgreSQL full-text search, 384-dimensional MiniLM vector retrieval and reciprocal-rank fusion.
- Personalized ranking with saved roles, locations, skills, salary floors and dealbreakers.
- Deterministic scores, reasons and exact evidence quotes from source postings.
- Authenticated FastAPI, hashed API keys, versioned preferences, rate limits, bounded agent tools and optional owner-checked feedback.
- Same-origin HTML, CSS and JavaScript demo, request-correlated logs and incremental embedding recovery.

Public live inference is disabled. The browser chat reports the API's authorization failure. Historical relevance awaits human review. Public deployment is postponed.

## Architecture

```mermaid
flowchart LR
  B[Same-origin workspace] --> A[FastAPI]
  A --> R[PostgreSQL full-text and pgvector]
  A --> P[Versioned preference memory]
  R --> K[C7 filters, ranking and evidence]
  P --> K
  K --> B
  B --> F[Owner-checked feedback API]
  F --> R
  B --> G[Authenticated bounded agent]
  G --> P
  G --> R
  I[Local pinned MiniLM] --> R
```

The stack uses Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL 16 with pgvector, sentence-transformers and Docker Compose.

## Demo screenshots

All screenshots use the eight original fictional demo postings and a disposable identity.

![Desktop search with original fictional postings](docs/screenshots/01-search-desktop.png)

![Personalized recommendations with exact evidence quotes](docs/screenshots/02-personalized-results-evidence.png)

Preference memory: [persisted preferences and version](docs/screenshots/03-preference-memory.png) · [evaluation comparison](docs/screenshots/04-evaluation.png) · [mobile layout](docs/screenshots/05-search-mobile.png) · [stored feedback](docs/screenshots/06-feedback-confirmation.png) · [disabled live inference](docs/screenshots/07-live-inference-disabled.png).

## Local production rehearsal

Use Docker Compose v2. The app binds only to loopback port 8092. PostgreSQL is not published to the host. This isolated stack uses persistent project-specific database and model-cache volumes. The production image pins Python and pgvector images by digest, exact Python runtime versions, and runs as UID 10001. Tests, historical data and local review packets are excluded.

From PowerShell, generate a separate local database password and start the stack:

    $dbPassword = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    $localConfig = "DEMO_DB_PASSWORD=$dbPassword" + [char]10 + "DEMO_PORT=8092" + [char]10
    [IO.File]::WriteAllText(".env.production", $localConfig, [Text.Encoding]::ASCII)
    Remove-Variable dbPassword, localConfig
    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml up -d --build --wait

Copy the already cached, pinned MiniLM artifacts to the dedicated demo cache, then seed eight original fictional postings:

    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml run --rm --no-deps --user 0:0 -v ./data/hf-cache:/source:ro app sh -ec "mkdir -p /cache/hub && cp -a /source/hub/models--sentence-transformers--all-MiniLM-L6-v2 /cache/hub/"
    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml run --rm --no-deps app python -m scripts.seed_demo

The application starts Alembic after PostgreSQL becomes healthy. The pinned model artifacts must be provisioned locally before the first search. Hugging Face offline mode is enabled. The demonstration does not require the historical C3 dataset. The actual local build, runtime measures, screenshots and remaining build limitation are in the [C12 release verification](docs/release-verification.md).

The development `.env` supports `APP_ENV`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, optional `DATABASE_URL`, and rate-limit settings. `GROQ_API_KEY` is used only by the separately authorized C8 verifier; the production demo does not receive it. Production Compose reads `DEMO_DB_PASSWORD` and optional `DEMO_PORT` from the ignored `.env.production`. It passes the database settings to the app on the private Compose network. `DEMO_PORT` defaults to 8092 and the host binding stays on loopback.

Open [http://127.0.0.1:8092/](http://127.0.0.1:8092/). The demo key remains in browser memory and clears on reload. Select **Start demo identity** to create a new identity.

To stop and remove only these demo resources:

    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml down --volumes
    Remove-Item -LiteralPath .env.production

## Search, preferences and feedback

The workspace supports anonymous search and personalized search with saved roles, locations, mandatory skills, salary floors, dealbreakers and nice-to-have preferences. Term fields are role, location, skill, work_type or seniority. The stored preference version is visible in the page. Remote status cannot be verified from the corpus and is disclosed as unsupported.

Recommendations use actual API fields. Missing salary and employer fields remain absent. Scores are ranking signals, not probabilities. Evidence quotes are exact source text. Postings are not verified current openings.

The existing identity endpoint issues one opaque bearer key. Only its digest is stored. The page keeps the raw key in tab memory, never in a URL, browser storage or log. Personalized search can opt in to owner-scoped match events with a match_event_id. Authenticated feedback records a positive or negative rating and optional note. One submission per event is permitted. Repeat submissions return 409. Unknown or foreign records return 404. Anonymous search preserves its existing response behavior.

For direct API use, keep the issued key in process memory and use the returned event ID for feedback:

```powershell
$identity = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8092/v1/users
$headers = @{ Authorization = "Bearer $($identity.api_key)" }
$preferences = @{
    roles = @('Java Backend Engineer')
    locations = @('Madison, WI')
    remote = $null
    min_salary = 100000
    must_have_skills = @('Java')
    dealbreakers = @(@{ field = 'work_type'; value = 'Contract' })
    nice_to_have = @(@{ field = 'skill'; value = 'PostgreSQL' })
} | ConvertTo-Json -Depth 8
Invoke-RestMethod -Method Put -Uri http://127.0.0.1:8092/v1/preferences `
    -Headers $headers -ContentType 'application/json' -Body $preferences
$search = @{ query = 'Java backend'; limit = 5; use_preferences = $true; record_matches = $true } |
    ConvertTo-Json -Depth 8
$matches = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8092/v1/search `
    -Headers $headers -ContentType 'application/json' -Body $search
$feedback = @{ match_event_id = $matches.results[0].match_event_id; rating = 1 } |
    ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8092/v1/feedback `
    -Headers $headers -ContentType 'application/json' -Body $feedback
Remove-Variable identity, headers, preferences, search, matches, feedback
```

Do not print or persist the one-time key. The port must match the `DEMO_PORT` in `.env.production`.

The conversational page calls the authenticated API and uses existing owner-checked continuation semantics. Public inference remains disabled, with no fake agent endpoint.

The app returns X-Request-ID and emits content-free structured events. Preference writes commit independently. A later failure can follow an already committed tool update. See the [C11 reliability report](docs/reliability-verification.md) and the [C8 agent verification](docs/agent-verification.md) for those boundaries.

## Evaluation

Eight author-labeled ranking cases use 12 original fictional postings. Empty-result and unsupported-remote behavior are checked separately.

| Retrieval configuration | Recall@5 | Recall@10 | nDCG@5 | nDCG@10 |
|---|---:|---:|---:|---:|
| PostgreSQL full text | 0.5833 | 0.5833 | 0.6888 | 0.6888 |
| Semantic vector | 0.8125 | 1.0000 | 0.9345 | 0.9605 |
| Hybrid RRF | 0.8125 | 1.0000 | 0.9453 | 0.9714 |
| Personalized reranking | 0.7708 | 1.0000 | 0.9402 | 0.9710 |

The offline FakeLLM agent met 13/13 scripted expectations. All 15 candidate IDs and source quotes passed, with zero observed hard-constraint violations. These synthetic results do not estimate historical relevance or live model quality.

Fifty historical persona/query cases generated 883 local pooled candidates. All remain ungraded. Historical relevance is pending human review. See the [C10 methodology](docs/evaluation-verification.md) and [sanitized aggregates](evals/results/summary.md).

## Development and regression checks

Copy .env.example to .env and set local database credentials. The development stack binds to loopback and stores its database in a persistent volume.

    Copy-Item .env.example .env
    docker compose up --build -d --wait
    docker compose exec app alembic upgrade head
    docker compose exec app alembic current
    docker compose exec app pytest -q
    docker compose exec app ruff check .
    docker compose exec app ruff format --check .
    docker compose exec app pip check
    docker compose exec app alembic check

With the approved local C3 sample at `data/sample.csv`, run the resource-enabled suite:

    docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -e C3_SAMPLE=/input/sample.csv -e C4_LIVE=1 -e C7_LIVE=1 -v "${PWD}/data:/input:ro" app pytest -q

The focused C12 checks are:

    docker compose exec app pytest -q tests/unit/test_demo.py tests/integration/test_feedback.py tests/integration/test_personalized_search.py

The accepted C11 baseline passed 139 ordinary tests with three resource skips, all 142 resource-enabled tests and 44 focused reliability tests. C10's synthetic scores and agent expectations were reproduced. C12's final suite results and local runtime measures are in the [release report](docs/release-verification.md).

    docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 app python -m scripts.simulate_updates
    docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -v ./data/evaluation:/workspace/data/evaluation app python -m evals

The update simulation inserted and embedded six fictional postings, skipped all on identical reload, edited two, deactivated one, injected a failed two-row embedding batch and re-embedded only the edited rows on recovery. Local timings are observations, not deployment guarantees.

## HTTP API

| Route | Purpose |
|---|---|
| GET /healthz | Process health and request correlation |
| POST /v1/users | Issue a single-display bearer key |
| POST /v1/search | Anonymous or personalized search |
| GET and PUT /v1/preferences | Read or replace saved preferences |
| POST /v1/chat | Authenticated bounded agent; public inference disabled |
| POST /v1/feedback | Record one rating for an owned match event |

The OpenAPI schema is at /docs. Historical data and review packets remain Git-ignored. External tester counts and real user feedback have not been established.
