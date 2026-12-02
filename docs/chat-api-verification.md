# Authenticated chat API verification

## HTTP contract

| Route | Principal and behavior |
|---|---|
| `POST /v1/users` | Public provisioning. An empty request or `{}` creates a UUID and returns `{user_id, api_key}` once with HTTP 201 and `Cache-Control: no-store`. Extra body fields are rejected. |
| `POST /v1/chat` | Requires bearer authentication. The JSON body contains a nonblank string `message` of 1–3,000 characters and an optional UUID `conversation_id`. Extra fields, query parameters and the `X-User-ID` header are rejected. Returns C8's validated `conversation_id`, `reply`, `matches` and `preferences_version`. |
| `GET /v1/preferences`, `PUT /v1/preferences` | Read or replace the authenticated user's versioned preferences. |
| `POST /v1/search` | `use_preferences: true` requires a bearer key. `false` and the existing omitted-field default allow anonymous search. An invalid supplied Authorization header yields 401 in either mode. |
| `GET /healthz` | Public health check. |

The job-detail operation remains an internal agent tool. C12 adds `POST /v1/feedback` for authenticated, owner-checked ratings on match events returned by personalized search. See the project README and C12 release verification for its request, duplicate behavior and browser flow.

### Credentials

Keys have the format `cmk_<32 lowercase UUID hex digits>.<43 URL-safe characters>`. The random suffix comes from 32 cryptographically random bytes. The UUID selects an indexed user row. Authentication requires a constant-time comparison with the persisted SHA-256 digest of the complete high-entropy credential. UUIDs on their own confer no access. Existing users keep their existing stored values. Provisioning writes only the digest. The creation model masks the key in its representation and reveals it only when serializing the creation response.

Missing, duplicated, malformed and invalid credentials on protected routes return 401 with a Bearer challenge. Authentication database failures return 503. Validation responses omit raw inputs. The supplied Uvicorn entry points disable access logging and forwarded-header processing. Applications consuming the creation response must store the key securely. This phase has no key reissue or recovery endpoint.

### Sanitized curl examples

These shell examples use a placeholder in place of a credential. Capture the provisioning response privately.

```sh
created=$(curl --silent --fail --request POST http://localhost:8000/v1/users)
curl --silent --header 'Authorization: Bearer <API_KEY>' http://localhost:8000/v1/preferences
curl --silent --header 'Authorization: Bearer <API_KEY>' --header 'Content-Type: application/json' \
  --data '{"message":"Find Java backend jobs."}' http://localhost:8000/v1/chat
```

Use the returned conversation UUID for subsequent turns. A persistent directive such as `Update my preferences to exclude Contract jobs and search again` enables the C8 write capability for that turn. Clients can explicitly grant or withhold the same permission with `X-Allow-Preference-Updates: true` or `false`. Other messages default to read-only. Only the current authenticated request supplies this permission. The existing agent withdraws write access after job content enters the model context.

### Model and data authorization

Groq approval covers the separate C8 synthetic verification runner. The HTTP server has no authorized real-provider binding. An authenticated, valid chat targeting an owned or new conversation therefore returns `503 provider_data_not_authorized` before creating messages or executing the agent. A configured provider key, caller header or request body cannot enable transmission. The HTTP tests inject FakeLLM at the server dependency boundary. They use the existing production agent, database, retrieval, ranking and evidence checks. The historical regression runs entirely offline.

## Ownership, concurrency and failures

Both the HTTP preflight and C8 backend scope a continuation by authenticated UUID and conversation UUID. Unknown and foreign IDs receive the same 404 before any agent call. A single process admits one in-flight continuation per owned conversation. An overlapping request receives 409 and can retry after the active turn completes. Independent conversations can proceed concurrently. C8 checks the preference version again before accepting recommendations and reports stale results as a conflict.

Authentication and ownership reads end their transactions before model invocation. The agent uses its existing short-lived tool transactions. Timeouts return 504, invalid final drafts return 502, and provider or database unavailability returns a controlled 503. A tool update that committed before a later failure survives. Earlier messages and traces can also survive, including in a newly created conversation whose final response failed. Retrying an HTTP request starts another turn. The service provides no cross-request idempotency or atomic rollback across provider calls.

## Rate limits

| Budget | Environment setting | Default | Principal |
|---|---|---:|---|
| Chat | `RATE_LIMIT_CHAT` | 10/minute | Authenticated UUID |
| Preferences and authenticated search, shared | `RATE_LIMIT_AUTHENTICATED` | 60/minute | Authenticated UUID |
| Anonymous search | `RATE_LIMIT_ANONYMOUS` | 30/minute | Socket peer IP |
| Provisioning | `RATE_LIMIT_PROVISION` | 5/hour | Socket peer IP |

Each fixed window starts on its first admitted request. A lock protects expiry, admission and increments. Rejection returns 429 with a positive integer `Retry-After` in seconds. A valid authenticated chat attempt consumes budget before ownership, provider or execution outcomes. Each budget tracks up to `RATE_LIMIT_MAX_KEYS` principals (default 4,096). Expired entries are removed on access. At capacity a new principal waits until the oldest window expires. Configuration values must be integers from 1 to 1,000,000.

These limits apply within one process, reset on restart, and are independent across replicas. Clients sharing a socket peer behind a proxy or NAT share an anonymous budget. Deployment behind a trusted proxy would require an explicit trust configuration. Groq retains its distinct provider request/token limits. The HTTP limiter provides no global provider spending ceiling.

## Acceptance evidence

The HTTP scenario provisioned two independent users in disposable PostgreSQL. The same Java search initially returned Contract job 1 and Full-time job 2. A's persisted exclusion advanced the preference version from 0 to 1, leaving exactly job 2 with the verified title quote “Java Engineer”. A detail follow-up returned job 2 and its stored metadata. B remained at version 0 and received both jobs until updating B's own preferences.

A's conversation contained 14 persisted messages and four linked tool traces, covering search, a preference update, a new search and a job-detail lookup in that order. The scenario used nine scripted model calls across both users. Missing or invalid authentication, foreign or unknown conversation IDs and an exhausted chat budget added zero calls. The concurrency test observed zero checked-out API database connections while the first request waited for FakeLLM and a second continuation received 409. The limiter's 20 concurrent attempts admitted exactly three at a configured limit of three.

```powershell
docker compose exec -T app pytest -q tests/integration/test_chat_api.py tests/unit/test_api_limits.py
docker compose exec -T -e HF_HUB_OFFLINE=1 app python -m scripts.verify_agent_offline
```

## Final verification

| Check | Measured result |
|---|---|
| Starting point | Clean local and remote `master` at `b33c1f6ad42eb5051670ee39360625f9424d2ddd`. Baseline ordinary suite 118 passed and 3 skipped. Resource-enabled suite 121 passed. |
| Final ordinary suite | 123 passed, 3 resource-dependent skips in 48.33 s. |
| Complete resource-enabled suite | 126 passed in 87.05 s. Both suites emitted the existing Starlette TestClient deprecation warning. |
| Code, dependencies and schema | Ruff lint passed and 102 files passed formatting. Pip found no broken requirements. Alembic reported head `0002_create_core_schema` and zero pending operations. No dependencies or migrations were added. |
| Running service | `/healthz` returned HTTP 200 with `{"status":"ok"}`. The served OpenAPI document listed six operations on five paths, the bearer scheme, optional anonymous search, the 201 provisioning response, and the expected chat request and response fields. |
| Historical corpus regression | Five offline scenarios, seven turns, zero hard-constraint violations and verified source evidence for every recommendation. The salary and required-skill case returned jobs 13079 and 14681. |
| Data integrity and cleanup | All 20,000 original historical jobs had current pinned MiniLM embeddings. Zero other job sources, users, preference versions, conversations, messages or tool traces remained in development. Only `careermatch` and `postgres` remained alongside the templates. |
| Provider and credentials | Zero real Groq requests and zero employer postings transmitted externally. The running app had no external model binding or Groq key. The 16 changed paths passed a scan for configured secrets, complete CareerMatch keys, other credential patterns and private/generated artifacts. |
