# C10 evaluation verification

**PARTIAL.** The harness ran end to end. The historical review packet contains 883 case–candidate pairs. All 50 historical cases are unreviewed. The synthetic results below establish that the harness works on known grades. Historical relevance and the effect of personalization on real searches still require human judgments.

## Reproduce the run

Start the project stack as described in the README. The historical run uses the imported C3 corpus and the current C4 embeddings. Both retrieval suites require the pinned MiniLM model in the local cache. The PostgreSQL development role needs its existing permission to create disposable databases for synthetic retrieval and agent evaluation.

```powershell
docker compose up --build -d --wait
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -v ./data/evaluation:/workspace/data/evaluation app python -m evals
```

The same recipe is available as `make eval`. With the host Python 3.12 environment, PostgreSQL settings, embedding dependencies and local model cache configured, run `python -m evals`. Use `--suite synthetic`, `--suite historical` or `--suite agent` to rerun one part. A complete run refreshes the combined summary. A suite run refreshes its own JSON and Markdown. The [saved JSON](../evals/results/summary.json) includes unrounded aggregates, counts, model revision, corpus fingerprint and local timings. The [saved tables](../evals/results/summary.md) contain the same run.

## Retrieval comparison

Each suite reads one repeatable-read, read-only snapshot. All four configurations use identical queries, hard preference conditions and request filters before SQL limits. PostgreSQL English full-text search and pgvector cosine search each contribute up to 50 candidates. The vector branch checks the model ID, vector presence and content/embedding hash equality. The hybrid branch applies production RRF with constant 60. The personalized branch reranks the first 50 fused candidates using the existing C7 relevance, role, location and nice-to-have weights (0.60, 0.15, 0.10 and 0.15) and their production normalization. All configurations return up to 10 rows. A regression test compares all four lists to their production entry points with a stale vector and an active dealbreaker.

The synthetic corpus contains eight original C8 fictional postings and four additional original postings. The ten author-defined cases include a grade for each of the twelve jobs. Eight ranking cases contributed equally to the following means. The expected empty and unsupported-remote cases passed their behavior checks and were excluded from ranking metrics.

| Retrieval configuration | Recall@5 | Recall@10 | nDCG@5 | nDCG@10 |
|---|---:|---:|---:|---:|
| PostgreSQL full text | 0.5833 | 0.5833 | 0.6888 | 0.6888 |
| Semantic vector | 0.8125 | 1.0000 | 0.9345 | 0.9605 |
| Hybrid RRF | 0.8125 | 1.0000 | 0.9453 | 0.9714 |
| Hybrid with personalized reranking | 0.7708 | 1.0000 | 0.9402 | 0.9710 |

On these fixtures, personalization moved some relevant jobs below rank five. Semantic search, hybrid RRF and personalized ranking all recovered every known relevant job by rank ten. The small authored corpus cannot establish production relevance.

Both retrieval suites found zero hard-constraint violations in their top-ten unions and zero personalized results with missing or invalid evidence. Local historical mean durations were approximately 8.8 ms for full text, 43.1 ms for semantic, 52.3 ms for hybrid and 58.0 ms for personalized. Component timings measure the individual branch, including query encoding in the semantic branch. Hybrid and personalized timings accumulate shared work. The personalized timing includes fetching source rows. These single-machine observations include concurrent test activity and are unsuitable for production latency estimates.

### Metrics and exclusions

A job is relevant for Recall when its grade is at least 1. Recall@k divides distinct relevant IDs in the first k positions by the number of known relevant IDs. DCG@k sums `(2^grade − 1) / log2(rank + 1)` over those positions, counting ranks from 1. nDCG divides by the ideal DCG obtained by sorting all judged grades descending at the same cutoff. Repeated IDs retain their positions and earn gain only on their first appearance. Missing positions and unjudged IDs earn no gain. Unjudged candidates have unknown relevance. The historical review gate requires complete grades for the union of all four top-ten lists before a case can contribute.

With positive ground truth, an empty result scores zero. With no positive judgments, both metrics are undefined and excluded. Expected empty, unsupported and awaiting-review cases also receive distinct exclusion reasons. Each reported configuration uses the same unweighted macro average over eligible cases. When there are no eligible cases, aggregates are JSON `null`. Local per-case JSON contains ordered stable source IDs, cutoffs, scores, exclusion reasons and timings.

### Review the historical candidates locally

The historical source is the reproducible 20,000-posting C3 sample of Arsh Koneru’s LinkedIn Job Postings dataset, with 20,000 current local embeddings. The 50 original query/persona templates cover engineering disciplines, internships, ambiguous and exact-term queries, salary, skills, location and work-type exclusions. Of the 50, 48 are ranking cases, one expects an empty result and one specifies an unsupported remote constraint. **No historical relevance metric is available for any configuration.**

1. Open `data/evaluation/review/<case_id>.json` locally. The case header contains the persona, query, preferences, hard filters and expected behavior. Each candidate has a stable source ID, title, metadata, up to 1,600 description characters and a source quote. Use the stable ID to consult the full local posting when the excerpt is insufficient.
2. Assign each pooled candidate a whole-number grade. Use **0** for irrelevant or violating a mandatory requirement, **1** for a partial match, **2** for a relevant match and **3** for a close match to the role, query and stated preferences. Leave uncertain grades as `null` and retain `unreviewed` until resolved. Candidate order is deterministic and hides the contributing systems and ranks. Judge the posting against the case before inspecting the ranking report.
3. Once every candidate in a ranking case is graded, change its top-level `status` to `human_reviewed`. Keep the case header, fingerprint, IDs and source data intact. The loader preserves reviewer edits, checks the pool and metadata and rejects incomplete approvals. Empty and unsupported cases remain behavioral checks.
4. Rerun the historical suite or the full command above. Inspect `data/evaluation/historical.json`, `historical.md` and the validated `historical-cases.jsonl` in that directory. For a changed corpus or pool, archive the old local packet before generating a fresh one. A grade applies only to its case and corpus. Review summaries should state the number of approved cases. Even after review, Recall is relative to the judged pool. Relevant historical jobs outside that pool may be missed by all four configurations.

Review packets, source text, per-case rankings, graded exports and raw historical data stay under Git-ignored `data/`. Only the original templates, fictional fixtures and aggregate snapshots are shared. Rights to transmit or redistribute underlying employer descriptions remain unresolved.

## Offline agent behavior

The production agent executed scripted FakeLLM decisions with real PostgreSQL tools, stored preferences, ranking, local MiniLM and evidence validation. Both tool connections and all identities used the disposable synthetic database. The 13 turns covered initial search, multi-turn updates and a later read-only search, contract exclusion, minimum salary and mandatory skills, detail lookup from an earlier result, an empty search, unsupported remote work, invalid tool arguments, successful and exhausted draft repair, and the round limit.

| Measure | Observed |
|---|---:|
| Turn expectations met | 13/13 |
| Correct tool sequences and error codes | 13/13 |
| Correct preference contents and versions | 13/13 |
| Schema-valid final responses on response-expected turns | 11/11 |
| First-pass valid on response-expected turns | 10/11 |
| Schema-valid responses across all turns | 11/13 |
| Candidate IDs matching the authorized ranked prefix | 15/15 |
| Mandatory-constraint violations | 0/15 |
| Exact source quotes, with evidence present on every match | 15/15 |
| Scripted model decisions / repair attempts | 41 / 2 |

Exhausting the single repair and hitting the round limit each produced its expected terminal error. All eleven successful turns passed persistence and tool-trace verification. Exact title/description substring checks establish quote provenance. They do not assess broader factual accuracy or how a real model would interpret a user request. Local median latencies were 3,942.5 ms for eight search calls, 14 ms for four preference updates and 11 ms for three detail lookups. The trace includes intentionally invalid and unsupported requests.

## Verification boundaries

C9 started at `5739b3ba25b73660805e9dbf48103eee4c9db1fa`. Its ordinary suite passed 123 with three resource skips, and its resource-enabled suite passed 126. C10 added eight metric/case-validation tests and one four-way PostgreSQL parity test.

| Final check | Result |
|---|---|
| Ordinary pytest | 132 passed, three expected resource skips in 47.66 s |
| Resource-enabled pytest | 135 passed in 86.49 s |
| Focused metric, review-gate and production-parity tests | Nine passed |
| Ruff and dependencies | Lint and formatting passed, pip reported no broken requirements |
| Alembic | `0002_create_core_schema` at head, zero pending upgrade operations |
| HTTP health | `GET /healthz` returned HTTP 200 with `{"status":"ok"}` |
| Development database after evaluation and tests | 20,000 jobs and 20,000 current embeddings. Zero users, preference versions, conversations, messages, tool calls or disposable databases remained. |
| Staged data review | 19 intended paths, zero configured secret, credential-pattern or restricted-path findings. Across 20,000 historical postings, zero source IDs or matching passages of 12 consecutive words appeared in staged additions. Review packets and raw data are ignored. |

Both test suites reported the pre-existing Starlette TestClient deprecation warning. The PowerShell Docker recipe was executed on Windows. A Make executable was unavailable on this host.

The C10 harness issued **zero real Groq requests**. It constructs FakeLLM directly and uses cached local embeddings. Public HTTP inference retains the C9 fail-closed behavior. Previously accepted C8 live evidence covers five authorized synthetic Groq conversations and has separate provenance and consumption records. [C8 agent verification](agent-verification.md).

```powershell
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q -rs
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -e C3_SAMPLE=/input/sample.csv -e C4_LIVE=1 -e C7_LIVE=1 -v "${PWD}/data:/input:ro" app pytest -q
docker compose exec -T app pytest -q tests/unit/test_evaluation.py tests/integration/test_retrieval_evaluation.py
docker compose exec -T app ruff check .
docker compose exec -T app ruff format --check .
docker compose exec -T app pip check
docker compose exec -T app alembic current
docker compose exec -T app alembic check
curl.exe -fsS http://127.0.0.1:8000/healthz
```
