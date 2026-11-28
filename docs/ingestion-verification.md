# C3 ingestion verification

## Dataset and sample

Arsh Koneru and collaborators published LinkedIn Job Postings (2023–2024) under CC BY-SA 4.0 on Kaggle. C3 uses version 13. Changes made locally include sample selection, column projection, joining skill labels, normalization and controlled edits to a verification copy. [Kaggle dataset](https://www.kaggle.com/datasets/arshkon/linkedin-job-postings/versions/13) · [License](https://creativecommons.org/licenses/by-sa/4.0/)

The downloaded ZIP was 166,472,808 bytes. Its SHA-256 was `4890ecccfdbd6b7ec0e57af6012cae2e960ba74c10702f5957be365469acc7a4`. Parsing logical CSV records in postings.csv yielded 123,849 postings with 123,849 distinct IDs. The sample contains the lowest 20,000 numeric IDs in archive order. This repeatable selection can favor older listings and is not a representative labor-market survey.

Preparation checks the archive digest, reads the CSVs directly from the ZIP, joins job-to-skill edges to skill labels, then replaces the output after the sample is complete. Raw and prepared files stay in the ignored data directory. Each complete CLI import requires a trusted expected count and a digest for that snapshot. The pinned prepared CSV digest is `dbbbf990d5590300993baa6bdb455ee6b2f41313538fa2b8b5ca3793be1ffb23`. Run the Docker commands in the [README](../README.md#import-the-c3-job-sample) to prepare, import or verify the sample.

## Mapping and normalization

| Input | Stored field | Rule |
|---|---|---|
| job_id | source_id | Positive decimal LinkedIn ID prefixed with `kaggle:arshkon:linkedin-job-postings:sample:`. This namespace identifies one managed sample. |
| title, company_name, location, description | title, company, location, description | Trim surrounding whitespace. Title is required. Preserve interior punctuation and line breaks. |
| formatted_work_type, formatted_experience_level | work_type, seniority | Keep supplied labels. Work type describes employment arrangement and does not imply remote status. |
| min_salary, max_salary, currency, pay_period | salary_min, salary_max | Parse nonnegative decimal bounds for explicit USD/YEARLY only. Other units or missing bounds produce NULL. No imputation or annualization. Median salary is not a bound. |
| listed_time | posted_at | Interpret integral Unix milliseconds in UTC. This records the listed timestamp. |
| jobs/job_skills.csv + mappings/skills.csv | skills | Join job_id and skill_abr to skill_name. The preparation step writes skills_json. Decode it, trim labels, deduplicate and sort case-sensitively. Missing links yield NULL. An explicit empty array stays empty. These source labels can describe broad skill categories. |
| Snapshot membership and database clock | is_active, updated_at | New and returning jobs are active. Only a confirmed complete snapshot can deactivate an absent job. Existing changed rows receive a new timestamp. |

Optional blank fields become NULL. Unknown metadata stays unknown. Quoted fields and multiline descriptions are parsed using Python's strict CSV reader. Missing or duplicate headers, incorrect row widths, invalid required or typed values, and duplicate job IDs abort the import. Both identical and conflicting duplicate IDs are rejected. One record cannot win by appearing later in the file.

**Synthetic normalized examples** (abbreviated for readability):

```json
{"title":"Specialist","company":null,"description":"Line one, \"quote\"\nsecond","skills":["Python","SQL"],"salary_min":"12000","posted_at":"2023-11-14T22:13:20+00:00"}
{"title":"Fixture role","description":null,"skills":null,"salary_min":null,"posted_at":null}
```

## Content identity and updates

The hash payload contains exactly title, company, location, work_type, seniority, salary_min, salary_max, description, skills and posted_at. SHA-256 runs over UTF-8 JSON with sorted object keys, compact separators, literal Unicode and JSON null. Salary bounds use fixed-point decimal strings with redundant fractional zeros removed. Zero is `"0"`. Dates use UTC ISO 8601 strings. Skill order and duplicate labels are normalized before hashing and storage. Job identity, activity, database timestamps, generated search fields and all embedding state are excluded.

The service validates the entire file before opening the write transaction. Under a PostgreSQL SHARE ROW EXCLUSIVE lock on jobs, it reads managed IDs, hashes and activity, compares records, then upserts new or changed content in batches of 500. The conflict target is the unique source_id. Unchanged active jobs receive no write. Reactivation with unchanged content updates only activity and timestamp. Changed reactivations count once under reactivated. The unchanged internal ID preserves match-event references. An existing embedding, model and embedded_hash survive a content change. A later embeddings task can compare hashes to find stale vectors.

The CLI defaults to partial mode. A complete import verifies the supplied file digest against a temporary copy, parses those exact bytes and checks the independent expected distinct row count. Supply the trusted digest and count from the snapshot producer. A count and digest computed from an already incomplete export cannot establish completeness. Never confirm an arbitrary subset as the complete managed sample. Other source namespaces are outside the deactivation query. Missing managed jobs become inactive at the end of the same transaction. Every database change commits or rolls back together.

On success, valid = rows read = inserted + updated + unchanged + reactivated. Deactivated counts existing rows absent from the file. Rejected is zero on successful imports. Validation stops at the first error and the CLI reports the reason and exits nonzero. Failed transactions commit zero changes. Parsing holds the sample in memory and the transaction blocks concurrent job writers while allowing ordinary readers. This design targets the requested sample size.

## Verification procedure

The scale test creates a disposable PostgreSQL database at the existing C2 revision. A SELECT captures source ID, internal ID, title, content hash, activity and updated_at for every row after each import. The repeat load must match the first snapshot exactly. The third load must preserve every ID and change the title, hash and timestamp of exactly the 100 chosen postings. Its modified file is a temporary copy outside the repo. Run the full suite with C3_SAMPLE set as shown in the README. Without the local archive sample, pytest skips the real-data scale test explicitly.

The smaller synthetic lifecycle test inserts two jobs and an unrelated job, adds embedding state and a match event, and verifies a partial edit leaves the absent job active. A complete one-row snapshot deactivates one row; reintroducing it reactivates the same ID and preserves the match event. The test additionally checks generated full-text updates, rejects empty, malformed and count-mismatched snapshots, and forces a database error during deactivation after an earlier upsert. Direct queries confirm rollback of both changes.

## Recorded results

The C2 baseline at 046fc21 passed 10 tests in 6.09 s. The packaged C3 suite with the pinned local sample passed 19 tests in 37.85 s. Both runs reported the existing Starlette TestClient deprecation warning.

| Real sample scenario | Valid | Inserted | Updated | Unchanged | Deactivated | Reactivated | Rejected | Ingestion duration |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| First load | 20,000 | 20,000 | 0 | 0 | 0 | 0 | 0 | 21.155 s |
| Identical repeat | 20,000 | 0 | 0 | 20,000 | 0 | 0 | 0 | 3.449 s |
| Exactly 100 edited titles | 20,000 | 0 | 100 | 19,900 | 0 | 0 | 0 | 1.961 s |

Durations cover opening the input through transaction completion in this Docker run. The first run also checked the published sample digest. Timings exclude the direct database verification queries. The synthetic lifecycle test observed zero deactivations on partial import, one on complete removal, and one reactivation on return. The CLI rejected an incorrect whole-file digest with exit status 1.

Ruff lint passed and Ruff formatting reported 34 files formatted in the packaged image. Alembic reported head 0002_create_core_schema and no new upgrade operations. The published health endpoint returned HTTP 200. Final catalog checks found zero jobs in the development database and zero disposable test databases remaining. No new Python dependencies or database migrations were introduced.
