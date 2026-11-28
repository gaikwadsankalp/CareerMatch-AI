# C5 hybrid retrieval verification

## Reproduce the checks

Use the README Docker setup with PostgreSQL, the C3 v13 sample and the C4 pinned MiniLM cache. On a new database, use C3 partial ingestion, then the C4 batch CLI without a limit. The existing development volume contains the verification corpus. Repeat ingestion and encoding are incremental.

```powershell
docker compose exec -T db psql -U careermatch -d careermatch -c "ANALYZE jobs"
docker compose exec -T -e HF_HUB_OFFLINE=1 app python -m scripts.verify_retrieval
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q -rs
docker compose run --rm --no-deps -e C3_SAMPLE=/input/sample.csv -e C4_LIVE=1 -e HF_HUB_OFFLINE=1 -v "${PWD}/data:/input:ro" app pytest -q
```

The verification script executes the three service operations and posts the same requests to the running HTTP server. It asserts matching service/HTTP result order, checks every candidate against the selected work type, and uses EXPLAIN ANALYZE with buffers on the same SQLAlchemy lexical and vector statements used in retrieval. To measure cold HTTP initialization, restart only the application before running it. The script also reports its own encoder cache lookup and initialization time. No planner path is forced.

## Retrieval semantics

Each request gets a session from the existing SQLAlchemy infrastructure. MiniLM encodes the query before the service opens a PostgreSQL transaction. One process-local client reuses the model; a lock bounds concurrent CPU encoding and protects first use. The vector validator checks output count, dimension, finiteness and nonzero norm and normalizes the result. A model failure returns a sanitized 503 response. Each hybrid request uses one short read-only REPEATABLE READ snapshot for both lists and any underfilled-vector check. Updates committed after this snapshot become visible on a later request. Call the standalone vector and hybrid operations with a fresh session.

The following SQL shows the statement shapes. `fields` denotes only public job fields. SQLAlchemy constructs predicates from typed filter values and binds user text, labels, arrays and numbers as parameters.

```sql
SELECT fields, ts_rank_cd(fts, plainto_tsquery('english', :query)) AS lexical_score
FROM jobs
WHERE is_active AND fts @@ plainto_tsquery('english', :query) /* plus requested filters */
ORDER BY lexical_score DESC, id ASC LIMIT 50;

SELECT fields, embedding <=> :query_vector AS distance
FROM jobs
WHERE is_active AND embedding IS NOT NULL AND embedded_hash = content_hash
  AND embedding_model = :model_identity /* plus the same requested filters */
ORDER BY distance ASC LIMIT 50;
```

The lexical query requires all non-stop query lexemes. PostgreSQL's cover-density rank uses the existing A-weighted title and B-weighted description. The controlled Kubernetes fixture put the title hit first and the description-only hit last within Boston. A query containing only stop words has no lexical candidates. SQL-like text remains a bound string. Observed English parser outputs were `c` for both C++ and C#, `net` for .NET, `node.js` for Node.js, `js` for JS and an empty query for “the and”. Stemming, punctuation loss and absence of acronym expansion limit technical exactness.

Semantic freshness requires two known, equal hashes (SQL equality excludes NULL) and the complete C4 model/revision/input-format identity. Stale or missing vectors can still qualify lexically. pgvector 0.8.7 strict iterative HNSW scanning can continue through filtered candidates. If a scan returns fewer than 50 and another eligible row exists, the service repeats the filtered query using an exact distance sort (`distance + 0, id`). That fallback can cost a scan of the qualifying set. If fewer than 50 actually qualify, all available rows suffice. Returned candidates are sorted by distance and ID. HNSW is approximate, including membership at a tied candidate cutoff.

Both branches require active jobs. Location, work type and seniority are whitespace-trimmed, case-sensitive exact labels. Required skills use PostgreSQL array containment, so every requested label must be present. Annual USD minimum and maximum constrain the known posted lower and upper bounds respectively. Unknown requested metadata fails its predicate. Salary intervals are not inferred from one known bound. Work type describes employment arrangement. It does not establish remote eligibility.

RRF uses one-based positions and one contribution per distinct internal job ID per list. A lexical first and semantic third earns `1/61 + 1/63`. Each branch supplies at most 50 candidates; fusion covers their union before the final 1–50 limit (default 10). Fused ties go to the lower ID. Component ranks are nullable. RRF measures rank agreement and carries no calibrated probability. Personalized preferences are reserved for C6 and requesting them returns 422.

## Manual protocol

Before inspecting results, five queries were selected: Kubernetes, Java backend developer, Python API developer, full stack engineer (Full-time), and machine learning engineer. The checks use historical postings. Topic observations below are qualitative; the measurements do not estimate recall or ranking quality on a labeled dataset.

## Automated verification

| Check | Result |
|---|---|
| C4 baseline on clean master at 960eabf | Ordinary suite: 28 passed, 2 resource skips in 9.33 s. Running those two tests with the local sample and model cache: 2 passed in 40.50 s. Health HTTP 200; C2 migration at head; no schema drift. |
| C5 offline suite | 40 passed and 2 optional resource tests skipped in 15.17 s. Query inference was injected for ordinary tests. |
| C5 full suite | 42 passed in 67.72 s with the real sample and cached model. The pre-existing Starlette TestClient deprecation warning remains. |
| Concurrency | A separate committed update deactivated the only eligible fixture job between lexical and vector SQL. Both ranks were 1 in the original snapshot. The next request returned an empty list. The injected encoder also verified no session transaction existed during inference. |
| Eligibility and errors | Disposable PostgreSQL fixtures verified title/body weighting, cosine ordering, hard filters, filter-before-limit behavior with 55 distractors, the 50-candidate cap, and missing/stale/incompatible vector exclusions. HTTP checks covered response fields, empty results, validation, unsupported preferences and sanitized database/model failures. |
| Code and runtime | Ruff lint and format checks passed; pip check found no broken requirements; Alembic reported no new upgrade operations. No new dependency, migration, table or service. |

The app uses the existing pinned C4 encoder, sentence-transformers/all-MiniLM-L6-v2 at revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41, with identity suffix title-description-v1. Compose now mounts the existing ignored Hugging Face cache and sets two OpenMP threads for the app. Development corpus preparation used the C4 CLI with six threads and batches of 32. During preparation the encoder container used 482–538 MiB in two samples; these are observations, not peak measurements. Docker reported 16 CPUs, 7.39 GiB RAM, and 942 GiB virtual filesystem space available at the measurement point. The existing database volume was retained.

## Search corpus and observed rankings

The development database started with zero jobs. The C3 loader inserted 20,000 distinct sample postings in 22.439 s with zero updates or rejections. C4 stored 20,000 real vectors in 564.119 s, including 503.876 s of inference, with zero failures or deferrals. All 20,000 jobs were active, had current model/hash identities and had 384-dimensional unit vectors. After ANALYZE, jobs and its indexes occupied 242 MB, including the 34 MB HNSW index. Only the development and postgres databases remained alongside PostgreSQL templates after testing.

Each row below used that same corpus. IDs are local jobs.id in rank order. The full-stack query required the exact Full-time work type. Every candidate in both branches and every HTTP result satisfied that filter. The other four queries used the default active-job constraint.

| Query | Lexical top 3 | Semantic top 3 | Hybrid top 10 |
|---|---|---|---|
| Kubernetes | 6927, 563, 1877 | 1877, 18565, 10258 | 1877, 563, 18565, 10258, 942, 12373, 9586, 5873, 9472, 9434 |
| Java backend developer | 2304, 356, 4583 | 1429, 356, 2346 | 356, 1429, 2304, 4583, 559, 164, 10245, 2497, 2394, 6614 |
| Python API developer | 9424, 8455, 10495 | 18161, 6479, 9424 | 9424, 1421, 10777, 8455, 6479, 10499, 18495, 10720, 8392, 18161 |
| full stack engineer | 3383, 16954, 6545 | 14392, 3383, 14538 | 3383, 14538, 14392, 6553, 6545, 6527, 6554, 6579, 463, 11976 |
| machine learning engineer | 15590, 12386, 15476 | 18598, 4768, 12497 | 15590, 18598, 12497, 12386, 664, 15476, 10644, 15497, 4768, 18767 |

- **Kubernetes.** Lexical retrieval led with Senior Software Engineer, Container Orchestration, followed by DevOps Engineer and Principal Container Platform Architect. The architect rose from lexical third and semantic first to hybrid first. Backend Node JS Developer at hybrid fourth looks tangential by title. The lexical leader fell outside the hybrid top ten.
- **Java backend developer.** All three lexical leaders explicitly named Java backend development. Their hybrid ranks were third, first and fourth. Semantic retrieval put a Java full-stack role first. The hybrid list also admitted Frontend Developer at ninth.
- **Python API developer.** Python Developer led lexical and hybrid retrieval and ranked third semantically. Infrastructure API Engineer rose to third in hybrid. Software Test Engineer (Python) and Senior Data Engineer at seventh and eighth emphasize adjacent specialties.
- **full stack engineer.** The lexical winner, Full Stack Developer, ranked second semantically and first in hybrid. The semantic leader, Sr. Full Stack Engineer, ranked third in hybrid. All ten fused titles described full-stack work. Similar titles belonged to distinct job IDs.
- **machine learning engineer.** Senior Machine Learning Engineer led lexical and hybrid retrieval. The semantic winner, Staff Machine Learning Engineer, placed second in hybrid. A generic Developer title fell from semantic second to hybrid ninth. Its title alone leaves relevance uncertain.

## Observed latency

Milliseconds, one observation per method and query in the order shown. HTTP timings cover a real local request, including JSON serialization and response transfer. The first HTTP request initialized MiniLM in the server process. The remaining four reused it. The independent diagnostic process spent 0.003 s locating its cached model and 3.814 s loading it before the service measurements. The inference column is the encoder's timer during the standalone vector call. Vector total includes inference, the SQL round trip and candidate processing. Hybrid is a separate call that performs its own inference, both candidate reads and fusion.

| Query | Lexical | Vector total | Inference | Hybrid | HTTP |
|---|---:|---:|---:|---:|---:|
| Kubernetes | 15.20 | 68.89 | 13.42 | 67.94 | 4418.95 |
| Java backend developer | 3.03 | 73.97 | 9.41 | 70.78 | 75.83 |
| Python API developer | 3.94 | 59.98 | 8.37 | 65.07 | 68.74 |
| full stack engineer | 5.67 | 59.84 | 10.04 | 60.02 | 67.72 |
| machine learning engineer | 5.52 | 62.14 | 8.25 | 68.03 | 71.30 |

## PostgreSQL execution plans

Captured after ANALYZE on the populated development volume. Planner costs are estimates in PostgreSQL cost units. The Execution Time lines give measured milliseconds for one execution. The only substituted plan values are the long query vector literals.

The Kubernetes lexical query used the GIN bitmap index and ranked 169 matching active rows. For the production semantic query without user filters, PostgreSQL estimated 100 rows after the eligibility predicates, including the cross-column hash equality. In fact all 20,000 qualified. The chosen path computed exact distances and sorted the nearest 50. For Boston and Full-time, the composite index located 136 jobs and the filtered semantic query sorted only those rows. All eligibility checks remained in place.

```text
lexical
Limit  (cost=1264.52..1264.64 rows=50 width=217) (actual time=1.450..1.454 rows=50 loops=1)
  Buffers: shared hit=914
  ->  Sort  (cost=1264.52..1264.77 rows=100 width=217) (actual time=1.449..1.451 rows=50 loops=1)
        Sort Key: (ts_rank_cd(fts, '''kubernet'''::tsquery)) DESC, id
        Sort Method: top-N heapsort  Memory: 45kB
        Buffers: shared hit=914
        ->  Bitmap Heap Scan on jobs  (cost=922.87..1261.19 rows=100 width=217) (actual time=0.450..1.373 rows=169 loops=1)
              Recheck Cond: (fts @@ '''kubernet'''::tsquery)
              Filter: is_active
              Heap Blocks: exact=151
              Buffers: shared hit=914
              ->  Bitmap Index Scan on ix_jobs_fts  (cost=0.00..922.84 rows=100 width=0) (actual time=0.416..0.416 rows=172 loops=1)
                    Index Cond: (fts @@ '''kubernet'''::tsquery)
                    Buffers: shared hit=217
Planning:
  Buffers: shared hit=1
Planning Time: 0.131 ms
Execution Time: 1.476 ms
semantic
Limit  (cost=2797.57..2797.70 rows=50 width=221) (actual time=49.840..49.848 rows=50 loops=1)
  Buffers: shared hit=59782
  ->  Sort  (cost=2797.57..2797.82 rows=100 width=221) (actual time=49.839..49.844 rows=50 loops=1)
        Sort Key: ((embedding <=> '[384 coordinates]'::vector))
        Sort Method: top-N heapsort  Memory: 49kB
        Buffers: shared hit=59782
        ->  Seq Scan on jobs  (cost=0.00..2794.25 rows=100 width=221) (actual time=0.013..45.321 rows=20000 loops=1)
              Filter: (is_active AND (embedding IS NOT NULL) AND (embedded_hash = content_hash) AND (embedding_model = 'sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41:title-description-v1'::text))
              Buffers: shared hit=59782
Planning:
  Buffers: shared hit=1
Planning Time: 0.064 ms
Execution Time: 49.865 ms
filters
Index Scan using ix_jobs_filters on jobs  (cost=0.29..262.55 rows=142 width=8) (actual time=0.064..0.187 rows=136 loops=1)
  Index Cond: ((is_active = true) AND (work_type = 'Full-time'::text) AND (location = 'Boston, MA'::text))
  Buffers: shared hit=126 read=1
Planning Time: 0.071 ms
Execution Time: 0.201 ms
filtered semantic
Limit  (cost=263.27..263.27 rows=1 width=221) (actual time=0.560..0.565 rows=50 loops=1)
  Buffers: shared hit=523
  ->  Sort  (cost=263.27..263.27 rows=1 width=221) (actual time=0.559..0.561 rows=50 loops=1)
        Sort Key: ((embedding <=> '[384 coordinates]'::vector))
        Sort Method: top-N heapsort  Memory: 52kB
        Buffers: shared hit=523
        ->  Index Scan using ix_jobs_filters on jobs  (cost=0.29..263.26 rows=1 width=221) (actual time=0.016..0.513 rows=136 loops=1)
              Index Cond: ((is_active = true) AND (work_type = 'Full-time'::text) AND (location = 'Boston, MA'::text))
              Filter: ((embedding IS NOT NULL) AND (embedded_hash = content_hash) AND (embedding_model = 'sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41:title-description-v1'::text))
              Buffers: shared hit=523
Planning:
  Buffers: shared hit=4
Planning Time: 0.086 ms
Execution Time: 0.576 ms
```

### HNSW access path and iterative scanning

A separate diagnostic uses an existing job vector and the same bare cosine ordering. Removing eligibility predicates for this index probe isolates the ordering expression. The application uses the full predicates shown above. PostgreSQL selected the HNSW index without planner overrides. With the default scan setting this probe returned 41 of the requested 50 rows in 5.103 ms. With the application's strict iterative scanning setting, it returned 50 in 6.841 ms. Buffer state differed across runs.

```powershell
docker compose exec -T db psql -X -U careermatch -d careermatch -c "BEGIN READ ONLY; SET LOCAL hnsw.iterative_scan = strict_order; EXPLAIN (ANALYZE, BUFFERS) SELECT id FROM jobs ORDER BY embedding <=> (SELECT embedding FROM jobs WHERE id = 1877) LIMIT 50; ROLLBACK"
```

```text
 Limit  (cost=526.87..595.51 rows=50 width=16) (actual time=2.590..6.777 rows=50 loops=1)
   Buffers: shared hit=1467 read=1
   InitPlan 1 (returns $0)
     ->  Index Scan using jobs_pkey on jobs jobs_1  (cost=0.29..8.30 rows=1 width=86) (actual time=0.050..0.050 rows=1 loops=1)
           Index Cond: (id = 1877)
           Buffers: shared hit=6
   ->  Index Scan using ix_jobs_embedding on jobs  (cost=518.56..27976.00 rows=20000 width=16) (actual time=2.589..6.767 rows=50 loops=1)
         Order By: (embedding <=> $0)
         Buffers: shared hit=1467 read=1
 Planning:
   Buffers: shared hit=185
 Planning Time: 1.008 ms
 Execution Time: 6.841 ms
```
