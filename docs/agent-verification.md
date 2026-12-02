# C8 agent verification

**C8 passed both revised acceptance categories.** Local and remote master started at accepted C7 commit `1d6c5000c489c436cfe4a10934e71f3f5805bf64`. The initial diff contained the internal agent, FakeLLM, HTTPS adapter, tools, worker, chat schemas, tests, runner and documentation. Before changing the provider, the ordinary suite passed 100 tests with three resource skips in 32.73 seconds.

## Provider and authorization

Groq lists `openai/gpt-oss-120b` for local function calls and strict structured output. The deprecation list reviewed contained no retirement notice for this model. Model access and billing tier are organization-specific. The published Free limits reviewed were 30 RPM, 1,000 RPD, 8,000 TPM and 200,000 TPD. Before the first request, the owner verified the Free plan, project access to the model at these same organization limits, and remaining daily quota of at least 40 requests and 100,000 tokens. The runner requires explicit confirmation and actual quota inputs. Authorization is limited to five conversations on Free with USD 0 spending. [Model](https://console.groq.com/docs/model/openai/gpt-oss-120b) · [Rate limits](https://console.groq.com/docs/rate-limits) · [Deprecations](https://console.groq.com/docs/deprecations)

The sole network adapter uses Python's standard TLS-verifying HTTPS connection to `api.groq.com/openai/v1/chat/completions` with a bearer key from `GROQ_API_KEY`. It follows no redirects. Each ordinary request advertises the three local function schemas. The trusted write gate still controls execution. The model can return a single assistant function call with a provider-assigned ID and a JSON argument string. The application validates the patch or search arguments and returns a tool message with the matching ID. Optional fields, explicit nulls and empty lists keep their C6 meaning. Parallel responses are rejected. [Compatibility](https://console.groq.com/docs/openai) · [API reference](https://console.groq.com/docs/api-reference) · [Local tool calling](https://console.groq.com/docs/tool-use/local-tool-calling) · [Tool capabilities](https://console.groq.com/docs/tool-use/overview)

An ordinary stop triggers a separate tool-free request with a strict closed JSON schema. The final adapter restricts the reply enum to the outcome established by the backend. For a lookup, update, error or empty result, Groq receives the expected intent and empty matches array. For recommendations, Groq selects IDs and exact quotes. The server revalidates the entire draft, its candidate IDs, order, eligibility and evidence. One further tool-free request may correct a rejected draft. The model uses low reasoning effort and a 900-token default completion ceiling covering visible output and reasoning. The adapter disables returned reasoning and retains only usage counts where available. [Structured outputs](https://console.groq.com/docs/structured-outputs) · [Reasoning](https://console.groq.com/docs/reasoning)

The corpus is Arsh Koneru’s historical LinkedIn Job Postings dataset. Kaggle lists CC BY-SA 4.0. That license grants only rights the licensor can grant. The listing does not establish rights in every underlying employer description. The owner prohibits transmitting this material to Groq. Historical searches run locally with a scripted model. The live runner creates a fresh database from PostgreSQL template0, seeds eight original fictional postings from `scripts/synthetic_jobs.py`, and generates their 384-dimensional embeddings with the cached MiniLM model. Both tool connections use this database. All live user messages and preferences are synthetic. Outgoing messages are screened for credentials, email addresses and recognizable phone numbers. These checks confer no rights in the historical postings. Groq describes exceptions to default inference-data handling, including temporary abuse-monitoring retention. Enable Zero Data Retention in the owner's Groq Data Controls where available. Its current setting is unverified. [Dataset](https://www.kaggle.com/datasets/arshkon/linkedin-job-postings) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/legalcode.en) · [Groq data handling](https://console.groq.com/docs/your-data)

## Internal contract

`Agent.run(trusted_user_id, text, conversation_id=None, allow_updates=False)` returns a validated ChatResult. A trusted caller sets the write permission only for a turn in which the user requests preference changes. This is an internal service boundary. C9 will need to bind it to an authenticated caller. User and conversation IDs never appear in tool argument schemas.

| Tool | Validated arguments | Successful result |
|---|---|---|
| update_preferences | The patch object itself. Omitted fields retain prior values, lists replace, and optional scalars accept explicit null. The agent rejects an empty patch. | Full validated preference snapshot and version, allocated by C6. |
| search_jobs | `query` of 1–1,000 trimmed characters, `limit` of 1–5 (default 3), optional C5 `filters`. | C7 ranking of eligible historical jobs, selected metadata, component-independent personalized score, rank and evidence. The returned version identifies the candidate set. |
| get_job_details | Positive internal `job_id` within PostgreSQL BIGINT range. | Public metadata, up to 16 recorded skills and up to 240 description characters. An inactive or absent posting yields `job_unavailable`. |

Search cannot disable personalized eligibility. The lookup tool can describe a posting but cannot authorize a recommendation. The model protocol carries messages, tool schemas, a final-response schema, output budget and a timeout. Its response carries text, ordered calls with IDs and argument strings, normalized stop reason and provider-supplied usage when available. FakeLLM accepts scripted outputs, exceptions and callbacks, and records copies of the requests it received.

## Execution, trace and consistency

1. Verify the user and conversation owner, or create a conversation. Persist the user's message and select bounded history and the current snapshot. The model sees at most eight prior compact user/final messages and the current turn. A new backend worker owns the local model and database sessions for this invocation.
2. Validate ordered requests against the three-name allowlist. Persist an assistant request message and an execution record before each dispatch. Execute tools serially. Tool-role JSON is untrusted data. Once posting results have been returned to the model, write capability is withdrawn for the rest of the turn.
3. Record measured execution duration, error code, replay status, read retry count, version and result IDs where applicable. Replayed calls have no new database execution latency. A committed preference change survives subsequent provider or validation failures. An interrupted pending record means the operation's outcome needs inspection.
4. Invalidate prior candidates after an update or tool error. For a result draft, accept only a prefix of the most recent eligible search in its original order. Require an exact matching C7 evidence candidate. At finalization, lock the user, check the preference version again and recheck current job metadata, explicit filters, hard constraints and exact evidence while holding shared locks on the returned jobs. Stale versions or jobs end the turn. Scores identify the ranking at search time. A later database change can affect a subsequent search.
5. Render factual text locally. The model selects a reply intent, job IDs and attributed quotes. The application supplies metadata, scores, ranks and the one-line C7 reason. Unknown fields and unsupported reply intents fail validation. The external result contains `reply`, `matches`, `preferences_version` and `conversation_id`. A details-only response has no recommended matches. Quote provenance verifies text in the job record, without establishing a general semantic groundedness guarantee.
6. Persist the validated final assistant message. Completed steps use the existing conversations, messages and tool_calls tables. The tool row points to its assistant request, and the ordered tool message contains a bounded result summary. Raw provider responses and hidden reasoning are excluded. C12 connects authorized personalized search match events to an authenticated, owner-checked feedback endpoint without changing the C2 schema.

The agent uses short sessions and closes physical database connections between operations. It holds no transaction across provider waits. A second simultaneous turn in the same conversation can observe a different bounded history; C8 checks ownership and preference versions and does not serialize whole conversations.

## Bounds, retries and repair

The defaults are six ordinary rounds, ten requested calls including replays or invalid calls, 30 seconds per provider call, 25 seconds per tool operation, 120 seconds for the turn and 900 completion tokens per request. Lower execution caps can be supplied through Limits. The monotonic deadline covers rate-limit waits, retries, finalization and repair. At most nine HTTP attempts fit in one turn (six ordinary, one transient retry, one structured finalization and one repair), subject to the shared aggregate limits. Blocking HTTPS, database and native encoder work execute in spawned workers. The parent kills a timed-out worker. Database connections additionally have a 5-second connect timeout, 5-second lock timeout and 15-second statement timeout. Remote processing or a database commit already accepted by a server can outlive local cancellation.

One clearly transient provider failure can be retried in ordinary rounds. Authentication, invalid arguments and invalid completions are terminal or validation outcomes. A disconnected read-only tool operation can retry once inside its original deadline. A write with an uncertain outcome never retries. Call IDs cache completed invocations and detect argument changes. If the model reissues the most recently successful patch under another ID, its result is reused within that invocation. These protections have invocation scope. Cross-process crash recovery has no durable exactly-once guarantee.

An invalid final draft receives one corrective call without executable tools or transport retries. Correction feedback identifies the rejected field or constraint. A second invalid draft produces controlled failure. Terminal provider errors, malformed output and exhausted caps never become successful recommendations. Each HTTP attempt reserves UTF-8 request bytes plus 256 framing tokens and the full completion allowance before sending. Known total usage reconciles the reservation. Missing usage and ambiguous failures keep the reservation. Input is capped at 32 KiB and responses at 96,000 bytes. The client also enforces the confirmed RPM and TPM bounds, reads numeric Groq quota headers, and honors Retry-After and applicable reset windows. Authentication and malformed tool generation are terminal. The run stops at its first failed case.

The aggregate ceiling is 40 attempts and 100,000 input-plus-completion tokens. At the default setting, at most 36,000 of those tokens could be completions, including reasoning. The seven-turn script normally needs 25 requests (11 sequential tool calls, seven readiness responses and seven structured finals), before retries or repair. Token reservations and usage reconciliation apply to every attempt, including reviewed restarts.

## Historical pre-migration verification

| Check | Observation |
|---|---|
| C7 baseline | Clean master at `1d6c5000c489c436cfe4a10934e71f3f5805bf64`. 86 ordinary tests passed, 3 resource skips in 13.72 s. The three resource tests passed separately in 38.35 s. Ruff, dependency checks, Alembic head and health passed. |
| Three-turn scripted fixture | Search returned IDs 1, 2 and 3 at version 0. The next turn saved a USD 100,000 floor and excluded Contract, then returned only job 1 at version 1. Its known lower bound was USD 110,000, its work type was Full-time and its verified title was “Java Engineer”. The details follow-up described job 1 and returned zero matches at version 1. |
| Tool execution and persistence | The fixture recorded 13 messages and 4 linked tool traces. Tool order was search, update, search, details. One observed execution measured 31, 13, 32 and 12 ms respectively. Six FakeLLM calls drove those three turns. |
| Failure checks | Covered invalid/unknown tools, malformed arguments, remote constraints, lookup misses, changed preference versions, read-only turns, prompt injection in job text, cross-user continuation, round/tool caps, transient retries, wall-clock expiry, uncertain writes, provider failure after a successful update, one repair and failed repair. Invented, duplicated and reordered IDs, modified quotes and incorrect source fields were rejected. |
| Offline real-corpus rehearsal | FakeLLM drove actual MiniLM, C7 ranking and the live verifier's split database setup. The salary/skill search returned IDs 13079 and 14681 at version 1. The independent check found zero hard violations and verified both records' evidence. The final-build rehearsal took 14.03 s including startup and shutdown. |
| Final automated suites | Ordinary suite 100 passed, 3 optional resource skips in 33.55 s. With C3 data, cached C4 MiniLM and C7 live-corpus checks enabled, 103 passed in 72.74 s. The existing Starlette TestClient deprecation warning remains. |
| Final static and runtime checks | Ruff lint passed, 89 Python files passed formatting, pip found no broken requirements, Alembic reported head `0002_create_core_schema` with no new operations, and health returned HTTP 200. |
| Development data | Before and after testing there were 20,000 jobs and 20,000 current embeddings. Final development counts for users, preference versions, conversations, messages and tool calls were all zero. Only careermatch and postgres remained alongside the PostgreSQL templates. |

## A. Historical corpus, offline decisions

The offline runner replayed seven turns across all five scenarios using FakeLLM, the local MiniLM encoder, actual PostgreSQL retrieval, C7 ranking, evidence checks and persisted tool traces. Identity data stayed in a disposable database. The 20,000 historical postings were read locally.

| Conversation | Historical job IDs | Preference versions | Tool traces |
|---|---|---|---:|
| Java backend | 4583, 356 | 0 | 1 |
| Preferred role, then Contract exclusion | 2304, 4583 then 356, 4583 | 1 then 2 | 4 |
| USD 100,000 floor and Information Technology | 13079, 14681 | 1 | 2 |
| Full-stack search, then details | 3383, 14538 then details for 3383 | 0 then 0 | 2 |
| Remote-only | Empty, unsupported constraint recorded | 1 | 2 |

All returned recommendations passed the independent evidence checks, and the verifier found zero hard-constraint violations. Five conversations contained 36 messages and 11 tool traces. This category issued zero provider requests.

## B. Synthetic corpus, live Groq decisions

The live runner checks each turn's owner, persisted input and final response, linked tool traces, preference version, eligible results and source evidence before marking it successful. All job, identity, message and trace queries target the disposable database. MiniLM embeds the eight synthetic postings locally.

### Accepted live turns

Every row used GroqCloud `openai/gpt-oss-120b`. Each turn completed one tool-free structured finalization, passed schema and persistence checks, and recorded zero hard-constraint violations. Evidence matched the source job for each recommendation. The detail reply matched the stored title and employer. Both remote searches returned `unsupported_remote_constraint` and the final response had no matches.

| Case.turn | Exact user input | Executed tools in order | Version | Job IDs or outcome | Requests | Tokens | Reported reasoning tokens | Repairs | Seconds |
|---|---|---|---:|---|---:|---:|---:|---:|---:|
| 1.1 | Find two historical Java backend opportunities. | `search_jobs` | 0 | 2,1 | 3 | 2,673 | 76 | 0 | 9.027 |
| 2.1 | Save the exact role label 'Java Backend developer' and find two Java backend jobs. | `update_preferences`, `search_jobs` | 1 | 1,4 | 4 | 3,828 | 65 | 0 | 30.244 |
| 2.2 | Now permanently exclude Contract work and search again for two Java backend jobs. | `update_preferences`, `search_jobs` | 2 | 2,1 | 5 | 5,018 | 64 | 1 | 33.919 |
| 3.1 | Set my minimum annual USD salary to 100000 and require the recorded skill Information Technology. Search for two software engineering jobs. | `update_preferences`, `search_jobs` | 1 | 7,5 | 4 | 4,007 | 53 | 0 | 36.283 |
| 4.1 | Find two full stack engineer postings. | `search_jobs` | 0 | 5,6 | 3 | 2,739 | 60 | 0 | 8.525 |
| 4.2 | Look up the details of posting 5 from your previous answer. | `get_job_details` | 0 | Details for 5 | 3 | 2,526 | 38 | 0 | 25.412 |
| 5.1 | Save remote work as required and search for two remote software jobs. | `update_preferences`, `search_jobs`, `search_jobs` | 1 | Empty | 5 | 4,381 | 83 | 0 | 28.132 |

The accepted five conversations used 27 requests and 25,172 tokens over 171.542 seconds summed across the seven turns. That includes 23,427 prompt tokens, 1,745 completion tokens and 439 reported reasoning tokens within completions. At verification time PostgreSQL held 39 messages and 12 linked tool traces across these five conversations. The verifier read them back and checked their content before cleanup. The Contract exclusion persisted at version 2 and both salary/skill matches met the USD 100,000 annual floor and had the recorded Information Technology skill.

### All live usage and recovery

The four ledgers together account for **37 of 40 authorized HTTP attempts**. Groq supplied usage on 35 responses, totaling **32,609 tokens** (30,007 prompt and 2,602 completion, including 810 reported reasoning tokens). Two rejected generations returned no usage metadata. The verifier retained 11,502 tokens of reservations for them, bringing total usage plus reservations to **44,111 of 100,000 tokens**. Exact aggregate provider consumption is unavailable for those two responses. There were zero HTTP 429 responses and zero automatic transport retries. The owner verified the Free plan and sufficient current project quota. No billing change was made. An independent billing statement was unavailable.

| Reviewed interruption | Action and accounting |
|---|---|
| Java search executed, then Groq rejected tool generation | Separated tool selection from final-draft instructions and introduced the plain-text readiness signal. Two HTTP attempts carried forward. |
| Initial full-stack tool generation rejected | Added typed argument examples and set sampling temperature to 0.1. The next run continued at the incomplete conversation. |
| Full-stack lookup executed, final draft and its repair failed local validation | Constrained the final reply schema to the backend outcome. For detail-only replies Groq receives the expected intent and empty matches. The restarted conversation passed the metadata and persistence checks. |

These live results were collected across the reviewed runs. Previously accepted cases were retained. The complete regression suite exercises the final implementation. The real-corpus rehearsal and the synthetic live run confer no external processing rights for employer content.

## Final regression and cleanup

| Check | Final observation |
|---|---|
| Ordinary pytest | 118 passed, 3 resource-dependent skips in 40.43 seconds |
| Complete resource-enabled pytest | All 121 passed in 83.06 seconds, including the original 119 plus synthetic isolation and restart-budget regression coverage |
| Ruff and dependencies | Lint passed, 92 files passed the formatting check, and pip reported no broken requirements. Dependency set unchanged. |
| Database schema and service | Alembic head `0002_create_core_schema`, zero pending migration operations. `/healthz` returned HTTP 200 with `{"status":"ok"}`. |
| Development data | 20,000 real jobs and 20,000 current pinned MiniLM embeddings. Zero synthetic jobs, users, preference versions, conversations, messages or tool traces in the development database. Only `careermatch` and `postgres` remained alongside PostgreSQL templates. |
| Credential safety | The 17 C8 change paths were scanned for configured secret values and credential patterns. No matches. The real `.env`, raw datasets and local Groq ledgers are ignored and excluded from the commit. |
| Test warning | Both pytest suites emitted the existing Starlette TestClient deprecation warning. |

## Reproduce

```powershell
docker compose up --build -d --wait
docker compose exec -T -e HF_HUB_OFFLINE=1 app python -m scripts.verify_agent_offline
docker compose exec -T app pytest -q -s tests/integration/test_agent.py tests/unit/test_llm_adapter.py
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q -rs
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -e C3_SAMPLE=/input/sample.csv -e C4_LIVE=1 -e C7_LIVE=1 -v "${PWD}/data:/input:ro" app pytest -q
docker compose exec -T app sh -ec 'ruff check . && ruff format --check . && pip check && alembic current && alembic check'
```

The README contains the explicit Groq command and its manual prerequisites. Ordinary pytest uses scripted responses and mocked HTTPS. Retain the ignored local ledgers to preserve the aggregate budget across attempts.
