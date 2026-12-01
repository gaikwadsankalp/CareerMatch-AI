# CareerMatch AI

## HTTP API

`POST /v1/users` provisions a user and returns a one-time bearer key with HTTP 201. Send it in the `Authorization` header for `POST /v1/chat`, both preference routes and personalized search. Non-personalized search and `GET /healthz` remain anonymous.

Chat accepts `message` and an optional owned `conversation_id`. The public server currently returns `503 provider_data_not_authorized` before any model request because external authorization covers only the isolated synthetic verifier. The HTTP integration suite exercises the production agent, retrieval, ranking and memory with FakeLLM. See the [chat API verification report](docs/chat-api-verification.md) for examples, per-process rate limits and concurrency behavior.

## Internal conversation agent

C8 adds an internal Python service that accepts a trusted user UUID, a message and an optional owned conversation ID. It reads one bounded history and the current preference snapshot, then gives the model up to six ordinary rounds to call tools or signal that it is ready to finalize. The server renders the final `reply`, ranked `matches`, `preferences_version` and `conversation_id`.

| Tool | Behavior |
|---|---|
| `update_preferences` | Accepts the C6 patch fields directly. The trusted caller enables writes for a turn requesting a change. Execute updates before exposing retrieved posting text to the model. |
| `search_jobs` | Accepts a query, a limit of 1–5 and optional C5 filters. C7 supplies the eligible candidates, deterministic scores, order and evidence. |
| `get_job_details` | Accepts a positive internal job ID and reads an active posting's public metadata and a short excerpt. Only a search can authorize matches. |

Each write creates a new preference version. A later update invalidates earlier candidates. Before persisting a recommendation, the service locks the user's preference version, rechecks the job against hard constraints and explicit filters, and verifies the exact quote against that posting. Both remote and non-remote requirements produce the C7 unsupported-constraint outcome.

The default limits are ten tool requests, 30 seconds per provider request, 25 seconds per tool operation and 120 seconds per turn. The loop allows one transient provider retry and one tool-free repair of an invalid final draft. An unsuccessful repair ends the turn with a controlled error. Messages, tool requests, timings, errors and bounded summaries persist locally.

For offline verification, run `docker compose exec -T app pytest -q tests/integration/test_agent.py tests/unit/test_llm_adapter.py`. FakeLLM drives the same PostgreSQL memory, retrieval and tracing code as the external adapter.

The live adapter uses GroqCloud Free and `openai/gpt-oss-120b` over HTTPS. Tool selection is sequential. A separate tool-free call requests a strict JSON draft. Finalization, retry waits and the optional repair share the turn deadline. The five-conversation verifier caps the entire run at 40 provider attempts and 100,000 tokens. Spending authorization is USD 0.

C8 passed all five live scenarios using synthetic postings and all five offline scenarios using the historical corpus. The resource-enabled regression suite passed 121 tests.

The historical dataset stays local. To run all five scenarios with scripted decisions against the 20,000 embedded historical postings, use `docker compose exec -T -e HF_HUB_OFFLINE=1 app python -m scripts.verify_agent_offline`. This uses real retrieval, ranking and evidence validation.

Live Groq verification creates a fresh PostgreSQL database, inserts eight original fictional jobs, embeds them with the pinned MiniLM model, and uses that database for retrieval, memory and tool traces. External processing rights for the original employer content remain unverified. Its use with Groq is unauthorized.

Keep `GROQ_API_KEY` in the ignored local `.env` or process environment. Before a live run, verify the project’s Free plan, applicable model limits and sufficient current quota. For the following PowerShell command, set the four variables to the verified limits and available quota. Enable Zero Data Retention in Groq Data Controls where available.

```powershell
New-Item -ItemType Directory -Force data/c8-audit | Out-Null
docker compose run --rm --no-deps --env-from-file .env -e HF_HUB_OFFLINE=1 -v "${PWD}/data/c8-audit:/audit" app python -m scripts.verify_agent --run-five --confirmed-free --rpm $groqRpm --tpm $groqTpm --remaining-daily-requests $groqRequestsLeft --remaining-daily-tokens $groqTokensLeft
```

For an exported key, use `-e GROQ_API_KEY` in place of `--env-from-file .env`. The verifier records sanitized results in the ignored audit directory and refuses to overwrite an existing ledger. After diagnosing a recorded failure, `--resume-reviewed-failure` restarts that case with a fresh database and carries forward charged attempts and token reservations. A completed run or an uncertain outcome closes this path. [C8 verification report](docs/agent-verification.md)

## Preference memory

`GET /v1/preferences` returns `{"version": n, "preferences": {...}}` for the trusted user. An existing user with no history receives version 0 and an empty snapshot. Reading it creates no row. `PUT /v1/preferences` accepts the complete preferences object directly and returns the same envelope. Every accepted write appends one version, including identical replacements.

```json
{
  "roles": ["Backend Developer"],
  "locations": ["Pune"],
  "remote": true,
  "min_salary": 90000,
  "must_have_skills": ["Java"],
  "dealbreakers": [{"field": "work_type", "value": "Part-time"}],
  "nice_to_have": [{"field": "skill", "value": "SQL"}]
}
```

The five list fields default to empty arrays and accept up to 32 entries each. Labels are trimmed, case-sensitive and limited to 256 characters. Duplicates retain their first position. Each structured term has exactly a `field` (role, location, skill, work_type or seniority) and a label `value`. A dealbreaker that also appears as a desired value in the same category rejects the whole update. The nullable scalars are a Boolean remote preference and a nonnegative numeric annual USD salary. The normalized jobs lack a reliable remote-status field. Remote constraints are stored for later handling and cannot currently be verified against postings.

On PUT, omitted fields take their empty or null defaults. The internal patch service preserves omitted fields, replaces supplied lists, accepts `[]` to clear a list and accepts `null` to clear a scalar. Trusted personalized searches use the latest accepted version.

Both preference routes resolve the authenticated user from the bearer key. Each request uses that user's own version history. From a rebuilt Compose stack, run `docker compose exec -T app pytest -q tests/unit/test_preferences.py tests/integration/test_preference_memory.py`. The full schema, example responses, transaction behavior and concurrency results are in the [C6 verification report](docs/preference-verification.md).

## Search historical postings

`POST /v1/search` combines weighted PostgreSQL full-text retrieval with cosine-distance retrieval using the pinned local MiniLM encoder. Start Compose with `docker compose up --build -d --wait`. On an empty database, run the [C3 preparation and partial import](#import-the-c3-job-sample), then the [C4 embedding command](#run-embeddings) without `--limit` to cover the whole sample. The app mounts the local `data/hf-cache` at `/cache` and reuses its encoder across requests. Initial model loading requires the pinned files in the cache or network access to download them.

```powershell
$body = @{query='Java backend developer'; limit=10; use_preferences=$false} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/search -ContentType application/json -Body $body
```

The response contains a `results` array. This abbreviated scenario shows one complete synthetic result:

```json
{"results":[{"id":42,"source_id":"example-42","title":"Backend developer","company":null,"location":"Boston","work_type":"Full-time","seniority":null,"salary_min":null,"salary_max":null,"skills":["Java"],"score":0.03278688524590164,"lexical_rank":1,"semantic_rank":1}]}
```

The optional `filters` object accepts exact, case-sensitive `location`, `work_type`, `seniority` and `required_skills` (all labels required). `salary_min` requires a known annual USD lower bound at or above the request; `salary_max` requires a known annual USD upper bound at or below it. Filters combine with AND. Work type is the source employment arrangement. Missing metadata fails a requested constraint. Search always excludes inactive jobs.

Each retrieval path supplies up to 50 candidates. Reciprocal Rank Fusion adds `1/(60 + rank)` for each list containing the job. The response limit defaults to 10 and accepts 1–50. A missing component rank is JSON null. Queries accept 1–1,000 trimmed characters. Empty ordinary searches return HTTP 200 with `{"results":[]}`. Invalid requests return 422. Encoder and database failures return 503 with `embedding_unavailable` or `retrieval_unavailable`.

### Personalized search

Submit `{"query":"Java backend developer","limit":1,"use_preferences":true}` to the same endpoint. Include a valid CareerMatch bearer key for personalized ranking.

Both SQL candidate queries combine explicit filters with the stored annual USD salary floor, all must-have skills and every dealbreaker before limiting. A role exclusion compares the full job title. Skills compare exact, case-sensitive array labels. Missing metadata fails a requested hard constraint. A stored `remote=true` requires remote work and `false` requires non-remote work. Both return 422 with `unsupported_remote_constraint` because the corpus cannot verify work setting. Null leaves work setting unrestricted.

The ranker takes the first 50 eligible fused jobs. Hybrid relevance is RRF divided by its theoretical maximum of `2/61`. Role and location each score 1 for an exact preferred label and 0 otherwise. Nice-to-have coverage is the fraction of configured terms matched. The approved weights are **0.60 hybrid, 0.15 role, 0.10 location and 0.15 nice-to-have**. The ranker divides by the sum of applicable weights and applies the response limit after scoring. A configured feature with missing job metadata earns zero. With no soft preferences, results keep their RRF order.

This synthetic one-result response illustrates an exact preferred role with both retrieval ranks first:

```json
{
  "preference_version": 1,
  "results": [{
    "id": 42, "source_id": "example-42", "title": "Java Backend Developer",
    "company": null, "location": null, "work_type": null, "seniority": null,
    "salary_min": null, "salary_max": null, "skills": null,
    "score": 0.03278688524590164, "lexical_rank": 1, "semantic_rank": 1,
    "personalized_score": 1.0, "rank": 1, "preference_version": 1,
    "contributions": {"hybrid": 0.8, "role": 0.2, "location": null, "nice_to_have": null},
    "reason": "The posting’s title includes “Java Backend Developer”.",
    "evidence": [{"source": "title", "quote": "Java Backend Developer"}]
  }]
}
```

Reasons identify short, exact excerpts from the job's own title or description. Scores are ranking signals. For fixture tests, run `docker compose exec -T app pytest -q -s tests/unit/test_ranking.py tests/integration/test_personalized_search.py`. For five real-corpus checks, run `docker compose exec -T -e C7_LIVE=1 -e HF_HUB_OFFLINE=1 app pytest -q -s tests/integration/test_ranking_live.py`. See the [ranking verification report](docs/ranking-verification.md) for the independent eligibility checks and measured results.

The API is for local development. The ordinary PostgreSQL and API tests inject a deterministic encoder. Run `docker compose exec app pytest -q` and follow the [resource-dependent test instructions](#run-embeddings) for the full suite. See the [retrieval verification report](docs/retrieval-verification.md) for SQL, indexing, manual results, latency and limitations.

C1 provides the development API, its liveness endpoint, and a PostgreSQL database with a versioned pgvector baseline. The stack uses Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, PostgreSQL 16, pytest and Ruff.

C2 adds eight tables and SQLAlchemy models for users, jobs, preference versions, conversations, messages, tool calls, match events and feedback. PostgreSQL stores 384-component vectors through pgvector. HNSW supports approximate nearest-neighbor searches by cosine distance. PostgreSQL also generates a weighted English TSVECTOR from the title and description of each job. A GIN index supports matching its terms, and a composite B-tree supports structured job filters. [Schema definitions and verification](docs/schema-verification.md)

## Evaluate retrieval and agent behavior

Run `make eval` with the stack running and the C3 corpus and pinned MiniLM cache available. PowerShell can run the same evaluation directly.

```powershell
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -v ./data/evaluation:/workspace/data/evaluation app python -m evals
```

Eight scored fictional cases produced nDCG@10 of 0.6888 for full text, 0.9605 for semantic search, 0.9714 for hybrid RRF and 0.9710 for personalized ranking. Two additional cases checked empty and unsupported behavior. The offline FakeLLM agent met all 13 turn expectations with 15 source-backed matches and zero hard-constraint violations. The ordinary suite passed 132 tests with three resource skips. All 135 passed with resources enabled. C10 made zero provider requests.

Historical relevance is pending human review. The local packet in `data/evaluation/review/` contains 883 pooled case–candidate pairs from the 20,000 historical jobs across 50 cases. Keep these materials local. The [evaluation report](docs/evaluation-verification.md) gives all four metrics, test counts, scoring conventions and reviewer instructions. The [C8 report](docs/agent-verification.md) records the earlier live synthetic Groq verification.

## Reliability and request logs

Every application HTTP response carries `X-Request-ID` when headers can be sent. Supply a lowercase UUIDv4 to correlate requests with the JSON events on stderr. The records contain route templates, status, durations and error categories. Agent, tool, query-embedding and retrieval events share the ID across worker boundaries. The API returns bounded errors for provider, embedding and database failures. Individual tool writes can remain committed when a later step fails.

Run the update simulation from PowerShell with the existing model cache and stack:

```powershell
docker compose exec -T -e HF_HUB_OFFLINE=1 app python -m scripts.simulate_updates
```

Six synthetic postings were inserted and embedded. Reloading the same snapshot changed zero rows and wrote zero vectors. The next snapshot edited two, retained three and deactivated one. A controlled encoder failure wrote zero vectors. Recovery re-embedded exactly two rows and restored five searchable postings. The ordinary suite passed 139 tests with three resource skips, all 142 resource-enabled tests passed, and the focused reliability run passed 44. C10 historical relevance still awaits human review. The [C11 verification report](docs/reliability-verification.md) includes the failure-injection commands, rollback and retry behavior, log examples and limitations.

## Start with Docker Compose

Install Git and Docker with Compose and start the Linux container engine. Run these PowerShell commands from the repository root. Copy the example on first setup only.

```powershell
Copy-Item .env.example .env
docker compose up --build -d --wait
docker compose ps
curl.exe -i http://localhost:8000/healthz
```

A healthy API returns HTTP 200 and `{"status":"ok"}`. Compose waits for PostgreSQL to accept connections, then runs the migration before starting Uvicorn. Both published ports bind to the local machine. Rebuild after source changes. Use `docker compose down` to stop the stack and retain the named database volume.

## Import the C3 job sample

C3 uses Arsh Koneru and collaborators' version 13 of LinkedIn Job Postings (2023–2024). It has 123,849 distinct postings. Preparation selects the 20,000 lowest numeric LinkedIn job IDs and joins the supplied skill mappings. The publisher lists CC BY-SA 4.0. Attribute the source, identify changes, and apply ShareAlike when sharing adapted data. Downloads and samples stay in the ignored local data directory. [Kaggle dataset](https://www.kaggle.com/datasets/arshkon/linkedin-job-postings/versions/13) · [License](https://creativecommons.org/licenses/by-sa/4.0/)

From the project root in PowerShell, after building the app:

```powershell
New-Item -ItemType Directory -Force data | Out-Null
docker compose run --rm --no-deps -v "${PWD}/data:/input" app python -m scripts.download_data --directory /input
docker compose run --rm --no-deps -v "${PWD}/data:/input:ro" app python -m scripts.load_jobs /input/sample.csv --partial
```

Partial mode updates only the supplied IDs. For a **confirmed complete snapshot** of this same managed sample, supply the expected unique row count and the trusted SHA-256 of the prepared file. The following command targets the configured development database and marks missing managed jobs inactive. Use it only when this sample is authoritative for that scope.

```powershell
docker compose run --rm --no-deps -v "${PWD}/data:/input:ro" app python -m scripts.load_jobs /input/sample.csv --complete-snapshot 20000 --sha256 dbbbf990d5590300993baa6bdb455ee6b2f41313538fa2b8b5ca3793be1ffb23
```

The loader trims surrounding whitespace, interprets explicit annual USD pay, converts millisecond dates to UTC, sorts and deduplicates skills, and hashes normalized content. It preserves existing embeddings and skips unchanged active rows. To run all tests including the real-data verification against disposable databases:

```powershell
docker compose run --rm --no-deps -e C3_SAMPLE=/input/sample.csv -v "${PWD}/data:/input:ro" app pytest -q -s
```

For mappings, hash rules, scope limitations and measured counts, see the [C3 verification report](docs/ingestion-verification.md).

## Configuration

C4 adds incremental local sentence embeddings. The Docker build installs the approved CPU versions of PyTorch (2.9.1+cpu), Transformers (4.57.6) and Sentence Transformers (5.1.2). The first inference downloads the pinned MiniLM snapshot into `HF_HOME`. Budget about 91 MB for model weights plus tokenizer and configuration files. [Model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)

### Run embeddings

For development data, first prepare and load the approved sample using the C3 partial-import command above. The embedding command only processes existing active jobs. From PowerShell:

```powershell
New-Item -ItemType Directory -Force data/hf-cache | Out-Null
docker compose run --rm --no-deps -e HF_HOME=/cache -e OMP_NUM_THREADS=2 -v "${PWD}/data/hf-cache:/cache" app python -m scripts.embed_jobs --batch-size 8 --limit 16
```

Omit `--limit` to process all pending rows visible to the run. The default batch size is 32. After the first download, add `-e HF_HUB_OFFLINE=1` to reuse the mounted cache offline. The title precedes the description. The encoder truncates inputs beyond 256 word pieces and produces one normalized 384-dimensional vector per job. It tracks the model name, revision and text-format version alongside the embedded C3 hash.

Ordinary tests use deterministic fake vectors and disposable PostgreSQL databases. With the Docker stack running, `docker compose exec -e HF_HUB_OFFLINE=1 app pytest -q -rs` works without model weights or a dataset. For the full suite with both optional checks, prepare the C3 sample first:

```powershell
docker compose run --rm --no-deps -e C4_LIVE=1 -e C3_SAMPLE=/input/sample.csv -e HF_HOME=/cache -e OMP_NUM_THREADS=2 -v "${PWD}/data:/input:ro" -v "${PWD}/data/hf-cache:/cache" app pytest -q
```

The live test takes three real postings into a disposable database. For transactions, failure recovery, measured timings and resource usage, see [C4 embedding verification](docs/embedding-verification.md).

### Application and database settings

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
uvicorn app.main:app --reload --no-proxy-headers --no-access-log
```

Set the shell variables to match your own database if you customized the example. Host processes read their environment directly. Use `pytest tests/unit` for the isolated health test and `ruff format .` to format the working tree.

Uvicorn serves the FastAPI application. Psycopg provides the PostgreSQL driver, with binary wheels for local setup. HTTPX supplies the HTTP client used by FastAPI's TestClient.
