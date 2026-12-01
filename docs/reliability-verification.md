# C11 reliability and observability

## Request correlation

CareerMatch writes one JSON event to stderr when an HTTP request finishes. A caller can supply one lowercase, hyphenated UUIDv4 in `X-Request-ID`. A missing, repeated or malformed value receives a fresh UUIDv4. The application returns it on success and error responses. The ID is a correlation aid. Authentication and conversation ownership still use the existing bearer-key and database checks.

The HTTP record contains UTC time, severity, method, matched route template, status, duration in milliseconds and error category. Unknown paths become `unmatched` and unrecognized methods become `OTHER`. Agent, tool, query-embedding and hybrid-retrieval events carry outcome and local elapsed time. Tools include an allowlisted name, replay flag and retry count. A request-scoped context variable crosses FastAPI’s async-to-sync handoff. Spawned workers receive its value explicitly. CLI events have a null request ID. Logging reads no request bodies, query strings, tool arguments, exception messages or provider responses. Uvicorn access logging is disabled in the documented launch commands.

The health probe returned the same request ID as this application log. The second record came from a local CLI query embedding during the simulation.

```jsonl
{"timestamp":"2026-12-01T18:17:35.723+00:00","severity":"INFO","event":"http.request","request_id":"4d845a4f-74a0-4c46-9193-3af901afe3fe","method":"GET","route":"/healthz","status":200,"duration_ms":0.746,"error_category":null}
{"timestamp":"2026-12-01T18:17:44.353+00:00","severity":"INFO","event":"embedding.query","request_id":null,"duration_ms":10.317,"outcome":"success","error_category":null}
```

## Failure boundaries

| Controlled condition | Observed behavior |
|---|---|
| First ordinary model decision times out | One permitted retry succeeds. Two attempted model decisions, one final response. A repeated timeout returns HTTP 504. |
| Provider disconnects after a preference write in a continuing conversation | One bounded ordinary-decision retry, then HTTP 503. One preference version remains committed. A later search in the same conversation succeeds. |
| Malformed provider JSON | The actual adapter with mocked HTTPS returns `invalid_provider_response`. A subsequent valid response succeeds. HTTP maps this category to 502. |
| Invalid final JSON twice | One tool-free repair, then HTTP 502 `invalid_agent_response`. A subsequent turn succeeds. Tool execution and writes are never invoked by repair. |
| Database connection fails during authentication | A controlled connection creator raises an operational error. The API returns HTTP 503 `authentication_unavailable` with zero model calls. Restoring the normal dependency restores chat. |
| Persistence fails after SQL flush and before commit | The production provisioning endpoint returns HTTP 503. The disposable user count is unchanged after rollback. The next provision succeeds. |
| Encoder fails on two stale rows | The batch writes zero vectors. Stored vectors, model IDs and embedded hashes match the pre-failure snapshot. Both rows stay out of semantic search until recovery. |
| Unexpected handler exception | HTTP 500 `internal_error`, an opaque correlation ID and a fixed error category. No stack, exception message or raw path in the response or application record. |
| Overlapping requests | Two concurrent handlers observe their own IDs. Their success and failure records retain the correct ID and route template. |
| Authentication, ownership and rate-limit rejection | Existing HTTP integration tests verify zero additional model calls. The authenticated public chat route still rejects live inference. |

A turn consists of multiple short transactions. Starting a turn can commit its conversation and input message. Tool requests and pending traces, completed preference updates, completed traces, tool messages and final assistant messages each have their own commit boundaries. A later provider error can leave earlier writes and an assistant failure record. A worker interruption can leave a pending trace, including when a write committed before its acknowledgment arrived. The current failing transaction rolls back. The agent deduplicates repeated calls within a turn and can retry one recognized, interrupted read within the original deadline. It does not automatically retry mutations. A new HTTP request is a new turn and has no cross-turn idempotency guarantee.

A response that has already sent headers cannot change its status or add headers. An interrupted stream is terminated with a sanitized error. A route’s HTTP 503 category is intentionally broad. Correlated operation events and the route’s existing public error code provide additional detail. Timings include local scheduling and model/worker startup where applicable.

## Incremental update simulation

The CLI creates a UUID-named database from PostgreSQL template0. Its context manager cleans up only the database it successfully created. Before ingesting, the simulation checks its actual database name against the disposable URL and requires an empty jobs table. It feeds six original fictional postings through production ingestion as complete snapshots and calls production embedding and semantic retrieval with the pinned, cached MiniLM model. An omitted posting becomes inactive. Partial imports retain their existing ingestion semantics.

| Stage | Inserted | Updated | Unchanged | Deactivated | Vectors written | Semantic results |
|---|---:|---:|---:|---:|---:|---:|
| Initial complete snapshot | 6 | 0 | 0 | 0 | 6 | 6 |
| Identical reload | 0 | 0 | 6 | 0 | 0 | — |
| Edited complete snapshot | 0 | 2 | 3 | 1 | 0 | 3 |
| Injected encoder failure | — | — | — | — | 0 of 2 eligible | 3 |
| Recovery with MiniLM | — | — | — | — | 2 of 2 eligible | 5 |

Every import had zero rejects and zero reactivations. The identical reload had zero eligible embedding jobs. Recovery changed stored embedding state on exactly the two edited source IDs. The omitted posting stayed inactive. A final pending-work check found zero eligible jobs.

## Verification results

| Check | Measured result |
|---|---|
| Accepted C10 baseline | Clean local and remote master at `aa5361c2fcfff7e8bc1c1ae481d49873ba9e8f0a`. Ordinary 132 passed, three resource skips. Resource-enabled 135 passed. |
| Final ordinary and resource-enabled tests | 139 passed and three resource skips in 52.36 s. All 142 passed with resources in 94.78 s. |
| Focused failure, logging, transport, agent and embedding tests | 44 passed in 39.56 s. All suites reported the existing Starlette TestClient deprecation warning. |
| Runtime checks | Ruff lint and format passed. Pip found no broken dependencies. Alembic reported `0002_create_core_schema` at head and zero pending upgrade operations. The running HTTP health probe returned 200 and a matching log correlation ID. |
| C10 synthetic retrieval | Eight scored cases and two behavior cases on 12 fictional postings. All 16 aggregate scores matched the checked-in C10 baseline. nDCG@10 was 0.6888 full text, 0.9605 semantic, 0.9714 hybrid and 0.9710 personalized. |
| C10 offline FakeLLM | 13/13 expected outcomes, 11/11 expected final responses, 13/13 correct tool sequences and preference snapshots, 15 valid candidate IDs, 15 exact source quotes and zero hard-constraint violations. |
| Historical data and cleanup | The C10 corpus fingerprint matched, with 20,000 jobs and 20,000 current embeddings. Zero disposable databases, users, preference versions, conversations, messages or tool calls remained in development. |
| Changed-file scan | All 15 staged files passed checks for configured secrets, credential formats and restricted paths. Comparing them with 20,000 historical postings found zero source IDs, zero matching 12-word passages and zero complete descriptions of at least 32 characters. |
| Data handling | Zero real Groq requests. The running public app had no live model binding or provider key. C11 used controlled provider responses and local embeddings. Historical packet files remain ignored. All 50 review cases remain unapproved with zero assigned grades. |

The simulation measures recovery on synthetic input. Provider tests measure the adapter and agent’s handling of controlled failures. Historical relevance still requires actual human judgments. [C10 evaluation verification](evaluation-verification.md).

## Reproduction

From PowerShell at the project root, with the existing C3 sample and C4 model cache:

```powershell
docker compose up --build -d --wait
docker compose exec -T -e HF_HUB_OFFLINE=1 app python -m scripts.simulate_updates
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q tests/unit/test_observability.py tests/unit/test_llm_adapter.py tests/integration/test_chat_api.py tests/integration/test_incremental_embeddings.py tests/integration/test_agent.py
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q -rs
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -e C3_SAMPLE=/input/sample.csv -e C4_LIVE=1 -e C7_LIVE=1 -v "${PWD}/data:/input:ro" app pytest -q
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -v ./data/evaluation/c11:/workspace/data/evaluation app python -m evals --suite synthetic
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -v ./data/evaluation/c11:/workspace/data/evaluation app python -m evals --suite agent
docker compose exec -T app ruff check .
docker compose exec -T app ruff format --check .
docker compose exec -T app pip check
docker compose exec -T app alembic current
docker compose exec -T app alembic check
curl.exe -fsi http://127.0.0.1:8000/healthz
```

For host Python, use the README’s Python 3.12 database configuration and point `HF_HOME` at the populated local cache, then run `python -m scripts.simulate_updates`. Both invocations select offline model loading. The verified Docker command writes counts as JSON on stdout and operation logs on stderr.
