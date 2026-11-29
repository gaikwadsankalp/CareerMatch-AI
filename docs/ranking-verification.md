# C7 personalized ranking verification

## Request, identity and snapshot

Ordinary `POST /v1/search` retains the C5 response. With `use_preferences=true`, the API requires the same trusted user dependency as C6. Anonymous callers receive 401 with `user_context_required`, including callers supplying a UUID header. A trusted identity with no corresponding user receives 404. A known user with no history uses the C6 virtual version 0. The deployed stack has no identity bypass. Successful HTTP acceptance checks used test-scoped dependency injection.

The service reads one complete preference version and closes that transaction before query inference. That version governs the entire search, including if a concurrent write creates a newer version. Both job candidate reads, the vector fallback and evidence-text lookup use the C5 read-only repeatable-read snapshot. The response carries the version in the envelope and in each recommendation. A supported search with no eligible results returns 200, the selected version and an empty array.

## Eligibility before candidate limits

C5 binds explicit location, employment type, seniority, annual USD salary bounds and required skills through SQLAlchemy. Each selected C7 predicate below is ANDed with those same C5 predicates in **both** candidate queries. Conflicting constraints therefore yield an empty intersection. The query uses bound values. The following expressions show the generated SQL logic with parameter names abbreviated for readability.

| Hard requirement | SQL predicate | Missing or ambiguous metadata |
|---|---|---|
| Active posting | `jobs.is_active` | Only active rows qualify. |
| Annual USD minimum | `jobs.salary_min >= :floor` | An unknown lower bound fails, including when a maximum is known. |
| All required skills | `jobs.skills @> :required` | A missing array cannot establish containment. |
| Excluded role | `jobs.title NOT IN (:excluded_titles...)` | Compares full case-sensitive titles. No occupational taxonomy exists. |
| Excluded location, work type or seniority | `jobs.location NOT IN (...)`, `jobs.work_type NOT IN (...)`, `jobs.seniority NOT IN (...)` for configured fields | SQL NULL cannot establish eligibility. A preferred location only contributes to scoring. |
| Excluded skill | `array_position(jobs.skills, NULL) IS NULL AND NOT (jobs.skills && :excluded_skills)` | Missing arrays and arrays with unknown elements fail. An explicitly empty array has no recorded exclusions. |
| Remote setting | Both Boolean settings return 422 with `unsupported_remote_constraint` before query inference. Null adds no predicate. | True requires remote work, false requires non-remote work. Neither is verifiable from employment labels or titles. |

Skill inclusion and exclusion operate on exact stored array labels. C3's data contains broad categories and incomplete source annotations. Eligibility only establishes what the recorded metadata supports. The vector branch also requires an embedding with a current content hash and compatible model identity. Lexical results retain C5 eligibility for postings with stale or missing vectors.

Each branch ranks up to 50 eligible rows. The two lists are fused with one-based reciprocal ranks and k = 60. The first 50 unique fused jobs enter the ranker even for a final limit of 1. The API returns at most the requested 1–50 recommendations. In the filter-before-limit fixture all 50 unfiltered lexical hits and all 50 unfiltered vector hits had the excluded title Java. Both filtered queries recovered all 44 lower-ranked active alternatives. The top-50 scoring test also promoted the last eligible candidate to first with a final limit of one.

## Owner-approved scoring

| Feature | Weight | Raw value |
|---|---:|---|
| Hybrid relevance | 0.60 | `RRF / (2 / 61)`. Two first-place component ranks give the maximum. |
| Preferred role | 0.15 | 1 for an exact preferred title, otherwise 0. |
| Preferred location | 0.10 | 1 for an exact preferred location, otherwise 0. |
| Nice-to-have coverage | 0.15 | Count of matching distinct structured terms divided by the number configured. Each configured term contributes equally. |

The approved allocation gives query relevance the largest individual weight while allowing the explicit preferences to change the order of eligible jobs. The project owner approved the weights and remote interpretation before implementation. No weights were fitted to these queries.

Hybrid relevance is always applicable. Empty soft-preference lists drop out of the denominator. For each applicable feature, the returned contribution is its raw value times its weight divided by the sum of applicable weights. An omitted feature has a null contribution. A configured preference with unknown job metadata scores zero. The personalized score is the sum, in the interval [0, 1]. Weighted ties keep original RRF order, with job ID as the final sort key. With only hybrid relevance, normalization preserves base order. The original RRF score and its component ranks remain visible.

## Evidence and provisional reasons

Each result can carry one contiguous excerpt of up to 160 characters from its title or description. The selector checks title lines then description lines for literal query tokens or preference labels, ignoring case during selection. The quote keeps the original characters and case. Substring selection has no effect on eligibility or scores. If no term is found, the first nonblank source line supplies a bounded fallback. If both sources lack text, the result has empty evidence and reports the absence of an excerpt.

The independent validator checks that the quote is nonblank, within the character limit, and occurs verbatim in its declared source on that job. The one-line reason only attributes the verified excerpt to the source. This verifies provenance of the quote. It cannot establish broader claims about duties, qualifications or working conditions. Tests accepted the genuine description excerpt “Python APIs” and rejected altered capitalization, added punctuation, blank text, another job's text, an incorrect title attribution and an overlength quote. A long source-line test preserved the matching substring within the bound.

## Randomized PostgreSQL verification

Seed **71107** generated 120 valid input sets including 119 distinct preference payloads. The 100-row fixture includes NULL values, a salary exactly at the threshold, overlapping labels, an inactive row and 55 high-scoring distractors. The harness applied the saved version for every case. A separate Python oracle inspected original fixture columns, checked both the stored and explicit hard constraints, and compared the number of results to the eligible population capped at 50. Separate parameterized checks exercised each exclusion field in isolation on both candidate lists.

| Generated | Supported searches evaluated | Nonempty | Empty | Unsupported remote | Invalid payloads | Recommendations inspected | Dealbreaker violations | Other hard-constraint violations |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 120 | 112 | 83 | 29 | 8 | 0 | 442 | **0** | **0** |

## Historical corpus checks

Each request used the real MiniLM encoder and existing development jobs. Identity and all five persisted preference versions lived in a disposable PostgreSQL database. The FastAPI test client used the normal search route. SQLAlchemy bound the two identity tables to the disposable engine and all job reads to the development engine. The ordinary baseline search warmed the model before each timed request. Durations below are single local observations including preference lookup, inference, retrieval, reranking and response serialization.

Only the listed fields were configured in each snapshot. Candidate counts below are fused-list sizes at depth 50. SQL found 18,506 active jobs with a known work type other than Contract and 763 with a known annual USD minimum of at least 120,000.

| Query and snapshot | Base / eligible / returned | Ordinary RRF top 3 | Eligible RRF top 3 | Personalized IDs in order | Time |
|---|---|---|---|---|---:|
| Java backend developer, v1. Role `Java Backend developer`, desirable skill `Information Technology` | 50 / 50 / 5 | 356, 1429, 2304 | 356, 1429, 2304 | **2304**, 356, 1429, 4583, 559 | 89.51 ms |
| Python API developer, v2. Preferred location `Boston, MA` | 50 / 50 / 5 | 9424, 1421, 10777 | 9424, 1421, 10777 | **9424**, 1421, 10777, 8455, 6479 | 80.47 ms |
| full stack engineer, v3. Role `Sr. Full Stack Engineer`, excluded work type `Contract` | 50 / 50 / 5 | 3383, 14538, 14392 | 3383, 14538, 14392 | **14392**, 11976, 3383, 14538, 6553 | 77.56 ms |
| machine learning engineer, v4. Minimum annual USD salary 120,000 | 50 / 50 / 5 | 15590, 18598, 12497 | 15590, 12386, 18598 | **15590**, 12386, 18598, 15476, 15497 | 42.21 ms |
| remote developer, v5. Remote required | 50 / rejected before retrieval / no result list | 2935, 17435, 3491 | — | HTTP 422 | 5.59 ms |

| Winning job | Hybrid contribution | Role | Location | Nice-to-have | Personalized score | Verified title quote |
|---|---:|---:|---:|---:|---:|---|
| 2304 | 0.651042 | 0.166667 | — | 0.166667 | 0.984375 | Java Backend developer |
| 9424 | 0.843537 | — | 0 | — | 0.843537 | Python Developer |
| 14392 | 0.729730 | 0.200000 | — | — | 0.929730 | Sr. Full Stack Engineer |
| 15590 | 0.991935 | — | — | — | 0.991935 | Senior Machine Learning Engineer |

The role preference moved each of the Java and full-stack winners from eligible RRF rank 3 to personalized rank 1. The Python winner received no location credit and retained first place. Salary eligibility changed the machine-learning shortlist before fusion. With no soft preferences, its final order matched eligible RRF. All 20 returned jobs were checked against their original stored evidence fields, active status and applicable hard preferences. The examples describe historical postings. Relevance evaluation against labeled judgments remains for C10.

## Regression and reproduction

| Check | Observed result |
|---|---|
| C6 baseline | Clean master at `34a24952362d7e7784052356991f14c6da68e1a8`. Ordinary suite 73 passed, 2 skipped in 12.11 s. The two resource tests passed separately in 36.68 s. Health 200, C2 migration at head, no drift. |
| C7 ordinary suite | 86 passed, 3 optional resource checks skipped in 16.14 s. |
| Complete suite | 89 passed in 55.92 s with the C3 sample, C4 cache and C7 live corpus. The existing Starlette TestClient deprecation warning remains. |
| Tooling | Ruff lint passed, 70 files passed formatting, pip reported no broken requirements, and Alembic reported head `0002_create_core_schema` with no new upgrade operations. |
| Deployed endpoints | Health returned 200. Ordinary Java search returned 200 and IDs 356, 1429 and 2304. Personalized search with a caller-supplied UUID returned 401. |
| Corpus and cleanup | Before and after testing, development contained 20,000 jobs, 20,000 active current embeddings, zero users and zero preference versions. Only the development and postgres databases remained alongside templates. |

Run from the repository root with the existing embedded corpus, cached weights and approved C3 sample:

```powershell
docker compose up --build -d --wait
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q -rs
docker compose exec -T app pytest -q -s tests/integration/test_personalized_search.py
docker compose exec -T -e C7_LIVE=1 -e HF_HUB_OFFLINE=1 app pytest -q -s tests/integration/test_ranking_live.py
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -e C3_SAMPLE=/input/sample.csv -e C4_LIVE=1 -e C7_LIVE=1 -v "${PWD}/data:/input:ro" app pytest -q
docker compose exec -T app sh -ec 'ruff check . && ruff format --check . && pip check && alembic current && alembic check'
```
