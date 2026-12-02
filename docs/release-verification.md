# C12 release verification

## Result

**PASS — revised local C12 acceptance criteria.** A fresh no-cache application image was built with `Dockerfile.production`, started in an isolated production-shaped Compose project and passed the repeated smoke checks below. The direct download path stalled on the 184.4 MB pinned CPU PyTorch wheel, so the build used the existing local dependency image as its base. Before building, all **53 pinned production requirements** were checked against that image with zero version mismatches; `pip check` passed. No dependency versions changed. The default Dockerfile base remains digest-pinned Python 3.12, and its wheel install now allows a 600-second network timeout and five retries. The optional base-image arguments permit a reproducible offline build when an already verified exact-lock dependency image is available.

The fresh application image is `sha256:ad1b2f1aaa0cb50248100fd48fa48b8b44e6afb8bcd44691fd5c051a5719df9b` and measured **1,972,311,232 bytes** (about **1.84 GiB**, Docker's uncompressed image size). Its verified dependency base was `sha256:82cb3eaf21537508dd32379df770b6e5372762ed8033b1940937403d4d91009e`. These are local image measurements, not registry transfer size or deployment capacity estimates. A clean-machine download of the full wheel was not established over this network path; use the default pinned base and extended retry settings where direct download is available.

## Local production rehearsal

The release candidate ran in a separate checkout and Compose project, `careermatch-c12`, with a generated local password, a fresh disposable PostgreSQL volume and a separate MiniLM cache volume. Its app bound to `127.0.0.1:18092`; the database had no host-published port. PostgreSQL became healthy before app startup. The app applied Alembic migrations on startup and reported healthy. The app process ran as UID `10001`.

The test provisioned the pinned `all-MiniLM-L6-v2` revision into the demo-only cache and seeded eight original fictional postings. It reported eight inserts and eight actual embeddings. The following checks used the running FastAPI app and that database:

| Check | Observed result |
|---|---|
| `GET /healthz`, demo page and static assets | HTTP 200 |
| `/demo/corpus` | 8 fictional postings |
| Anonymous search | HTTP 200 with results |
| Personalized search | HTTP 200, 2 eligible recommendations, preference version 1 |
| Evidence and hard constraints | Exact source quotes present; zero Contract results with a Contract dealbreaker |
| Feedback | UI submission HTTP 201 and one persisted row; duplicate HTTP 409 |
| Public chat | HTTP 503 `provider_data_not_authorized`; no model request |
| Restart persistence | App returned healthy; preference version 1 and the feedback row remained in PostgreSQL |
| Model loaded, after search | App 334.1 MiB; PostgreSQL 42.65 MiB |

Memory readings came from `docker stats` on a host reporting 7.391 GiB to Docker. They are point-in-time local observations, not production capacity guarantees. The search lazily loads MiniLM.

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
| Fresh no-cache `Dockerfile.production` application build | — | Passed with verified exact-lock local dependency base; final image started and passed isolated smoke checks |
| Production dependency lock | — | 53 pinned requirements; zero mismatches; `pip check` passed |
| Gitleaks | — | Not installed in this environment; supplemental repository, image and key-pattern checks found no issues |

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

The application made **zero real Groq requests**. The production container had no Groq key, public chat returned before agent execution, and all external-inference behavior remained disabled. No historical posting content was sent to an external provider. The build context uses an allowlist; datasets, credentials, tests and review packets are not in the production image. A repository-history path scan found no non-example `.env` files or restricted `data` paths. A scan for known opaque API-key formats found no matches. The fresh image contained no `.env` files, CSV or ZIP datasets, tests tree, review tree or Groq key. Gitleaks was not installed, so its dedicated scanner could not be run.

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

When the large CPU wheel cannot be fetched reliably, build the application source layers on a previously verified image containing the exact pinned production lock. The completed C12 build used:

```powershell
docker build --no-cache --file Dockerfile.production `
  --build-arg RUNTIME_BASE=careermatch-c12-depcheck:latest `
  --build-arg INSTALL_RUNTIME_DEPENDENCIES=0 `
  --tag careermatch-c12-app:latest .
```

This skips the dependency download only because the base image had already been checked against all 53 pinned requirements and `pip check`; it does not change or relax the lock.

The C12 pytest commands and C10/C11 reruns are documented in the README and the linked phase verification reports. After a local rehearsal, remove only its dedicated named volumes with `docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml down --volumes`, then delete its ignored `.env.production` file.

## Scope limits and remaining caveats

- Public cloud deployment remains postponed; no provider, URL, public capacity or spend is claimed.
- Historical relevance labels remain pending human review. The synthetic metrics do not establish historical job quality.
- Public live inference remains disabled. C12 made zero Groq requests.
- Real user feedback and external tester counts have not been established; the persisted feedback result above was synthetic verification.
- A fresh no-cache `Dockerfile.production` build and production smoke run passed using the verified exact-lock local dependency base. The configured network path remained too slow to verify a clean download of the complete CPU PyTorch wheel from the default digest-pinned base. That direct download path should be rechecked on a clean machine with adequate package-source throughput; the local C12 image and smoke acceptance do not depend on it.
- Gitleaks was unavailable. Other documented repository-history, image-content and key-pattern checks completed without findings.
