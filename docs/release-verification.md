# C12 release verification

## Result

**PARTIAL.** The application, local production Compose configuration, synthetic data flow, browser UI, feedback API and regression checks passed. The ordinary production Dockerfile built successfully once with its pinned dependency lock earlier in the task. A later clean-checkout rebuild stalled while downloading the 184.4 MB pinned CPU PyTorch wheel. To finish runtime verification, the final candidate source was built on the existing locally built dependency image; `pip check` passed. A fresh clean-checkout build of `Dockerfile.production` could not be completed over the available download path.

The final candidate source overlay image measured **1,972,726,697 bytes** (about **1.84 GiB**, Docker's uncompressed image size). The earlier complete production image measured **1,972,177,967 bytes**. These are local image measurements, not registry transfer size or deployment capacity estimates.

## Local production rehearsal

The release candidate ran in a separate checkout and Compose project, `careermatch-c12`, with a generated local password, a fresh disposable PostgreSQL volume and a separate MiniLM cache volume. Its app bound to `127.0.0.1:18092`; the database had no host-published port. PostgreSQL became healthy before app startup. The app applied Alembic migrations on startup and reported healthy. The app process ran as UID `10001`.

The test provisioned the pinned `all-MiniLM-L6-v2` revision into the demo-only cache and seeded eight original fictional postings. It reported eight inserts and eight actual embeddings. The following checks used the running FastAPI app and that database:

| Check | Observed result |
|---|---|
| `GET /healthz` and demo page | HTTP 200 |
| `/demo/corpus` | 8 fictional postings |
| Anonymous search | HTTP 200 with results |
| Personalized search | HTTP 200, 2 eligible recommendations, preference version 1 |
| Evidence and hard constraints | Exact source quotes present; zero Contract results with a Contract dealbreaker |
| Feedback | UI submission HTTP 201 and one persisted row; duplicate HTTP 409 |
| Public chat | HTTP 503 `provider_data_not_authorized`; no model request |
| Restart persistence | App returned healthy in 2.65 seconds; preference version 1 and the feedback row remained in PostgreSQL |
| Model loaded, after search | App 332.9 MiB; PostgreSQL 41.12 MiB |
| Warm idle after restart | App 59.61 MiB; PostgreSQL 38.49 MiB |

Memory readings came from `docker stats` on a host reporting 7.391 GiB to Docker. They are point-in-time local observations, not production capacity guarantees. The search lazily loads MiniLM; its measured app memory is higher than the idle sample.

The browser checked desktop and 390 px mobile layouts in Chrome. The mobile document width matched the 390 px viewport. Safe rendering displayed only fictional database records, actual API scores, persisted preference version, exact evidence and sanitized evaluation aggregates. The browser kept its one-time API key in process memory; no screenshot or log contains it. The app container had no `GROQ_API_KEY` environment variable.

## Demo routes and feedback

The page is served at `/`. Static assets use `/demo/assets/style.css` and `/demo/assets/workspace.js`; `/demo/evaluation` serves the sanitized evaluation summary, and `/demo/corpus` identifies the dedicated eight-posting corpus. The UI supports anonymous search, API-key identity provisioning, personalized ranking, preference updates, feedback, evaluation results and the authenticated chat request. Chat remains explicitly disabled for public inference and shows the API's controlled 503 response.

Feedback requires authentication and an owned match event. Positive feedback was stored through the browser. A second submission for the same event returned 409. The integration checks also passed positive and negative ratings, malformed and invalid values, unauthenticated calls, unknown and foreign IDs, duplicate behavior, note bounds, transaction rollback/recovery, user isolation and rate limits.

## Automated verification

| Check | C11 accepted baseline | C12 result |
|---|---:|---:|
| Ordinary pytest | 139 passed, 3 resource-dependent skips | 152 passed, 3 resource-dependent skips |
| Resource-enabled pytest | 142 passed | 155 passed |
| Focused demo, feedback and personalized search | — | 21 passed |
| Ruff lint and format | Passed | Passed |
| Dependency consistency (`pip check`) | Passed | Passed |
| Alembic current / schema check | Passed | `0002_create_core_schema` at head; no new upgrade operations |
| Development health | HTTP 200 | HTTP 200 |

Both C12 full-suite runs showed the pre-existing Starlette `TestClient` deprecation warning. The resource-enabled run also checked the real 20,000-row import, actual MiniLM embedding path and personalized retrieval over the current development corpus.

The C10 synthetic retrieval suite was rerun offline on 12 original fictional postings, 12 current embeddings and 10 cases (8 scored, plus empty and unsupported behavior cases). Its metrics matched the accepted results:

| Retrieval configuration | Recall@5 | Recall@10 | nDCG@5 | nDCG@10 |
|---|---:|---:|---:|---:|
| Full text | 0.5833 | 0.5833 | 0.6888 | 0.6888 |
| Semantic vector | 0.8125 | 1.0000 | 0.9345 | 0.9605 |
| Hybrid RRF | 0.8125 | 1.0000 | 0.9453 | 0.9714 |
| Personalized hybrid | 0.7708 | 1.0000 | 0.9402 | 0.9710 |

The C10 production agent rerun completed **13/13** FakeLLM expectations, **15/15** candidate IDs, **15/15** exact source quotes and **zero** hard-constraint violations. The C11 update simulation inserted and embedded six synthetic postings; skipped all six on identical reload; updated two and deactivated one on the changed import; wrote zero embeddings during its injected two-row batch failure; and re-embedded both rows on recovery.

## Corpus, data and credential checks

The canonical development database still contains **20,000 active jobs and 20,000 current 384-dimensional embeddings**. Its source sample SHA-256 remains `dbbbf990d5590300993baa6bdb455ee6b2f41313538fa2b8b5ca3793be1ffb23`. Development users, preference versions, conversations, match events and feedback all remained at zero. C12 synthetic records stayed in the dedicated disposable database.

The application made **zero real Groq requests**. The production container had no Groq key, public chat returned before agent execution, and all external-inference behavior remained disabled. No historical posting content was sent to an external provider. The build context uses an allowlist; datasets, credentials, tests and review packets are not in the production image. A repository-history path scan found no non-example `.env` files or restricted `data` paths. A scan for known opaque API-key formats found no matches. Gitleaks is not installed in this environment.

## Screenshots

All seven files below were captured from the running local application with original synthetic postings:

- [Desktop anonymous search](screenshots/01-search-desktop.png)
- [Personalized recommendations and evidence](screenshots/02-personalized-results-evidence.png)
- [Preference memory and persisted version](screenshots/03-preference-memory.png)
- [Evaluation comparison](screenshots/04-evaluation.png)
- [Responsive mobile search](screenshots/05-search-mobile.png)
- [Feedback confirmation](screenshots/06-feedback-confirmation.png)
- [Public inference disabled](screenshots/07-live-inference-disabled.png)

## Reproduction commands

From a clean checkout with Docker Compose v2 and the pinned model snapshot provisioned locally:

```powershell
$dbPassword = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$localConfig = "DEMO_DB_PASSWORD=$dbPassword" + [char]10 + "DEMO_PORT=8092" + [char]10
[IO.File]::WriteAllText(".env.production", $localConfig, [Text.Encoding]::ASCII)
Remove-Variable dbPassword, localConfig
docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml up -d --build --wait
docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml run --rm --no-deps --user 0:0 -v "${PWD}/data/hf-cache:/source:ro" app sh -ec "mkdir -p /cache/hub && cp -a /source/hub/models--sentence-transformers--all-MiniLM-L6-v2 /cache/hub/"
docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml run --rm --no-deps app python -m scripts.seed_demo
```

The C12 pytest commands and C10/C11 reruns are documented in the README and the linked phase verification reports. After a local rehearsal, remove only its dedicated named volumes with `docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml down --volumes`, then delete its ignored `.env.production` file.

## Remaining acceptance items

- Public cloud deployment remains postponed; no provider, URL, public capacity or spend is claimed.
- Historical relevance labels remain pending human review. The synthetic metrics do not establish historical job quality.
- Public live inference remains disabled. C12 made zero Groq requests.
- Real user feedback and external tester counts have not been established; the persisted feedback result above was synthetic verification.
- The pinned dependency set and application source ran successfully in the local production-shaped stack. A direct clean-checkout rebuild of `Dockerfile.production` could not finish its large CPU PyTorch wheel download during this run; that reproducibility check remains open.
