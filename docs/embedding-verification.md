# C4 embedding verification

## Input and identity contract

Format `title-description-v1` uses the stripped title, two newline characters, then the stripped description. A missing or blank description yields the title alone. Labels and other structured metadata are excluded. Putting the title first keeps it visible when the model truncates a long posting.

The stored identity includes the Hugging Face model name, immutable repository revision and job input format version. A change to any component makes existing rows eligible again. The C3 content hash still covers all normalized fields, so a metadata-only edit may conservatively trigger another embedding. Both job documents and future query strings use the same CPU encoder and unit-length output convention.

## Processing and recovery

The EmbeddingClient protocol exposes model_id, dimension and embed(texts). Input order determines output order. LocalEmbeddingClient loads the pinned safetensors snapshot on its first nonempty batch and reuses the model. It accepts job documents or query strings. Before storage, the service checks the output count, 384 coordinates per input, a finite nonzero norm and unit-normalizes the values. The PostgreSQL vector uses single-precision components.

Model identity: `sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41:title-description-v1`. Both the upstream config and loaded encoder reported 256 word pieces. Long descriptions lose their tail at the tokenizer limit. C4 stores one vector per job. [Pinned model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41)

1. Count active jobs with a missing vector, missing embedded hash, distinct content hash or distinct model identity. PostgreSQL IS DISTINCT FROM handles NULLs. Rows lacking a C3 content hash are counted as deferred because their content version cannot be identified. Inactive jobs retain their vectors. Reactivated jobs qualify under the usual rules.
2. Read only IDs, source text, content hashes and stored model identities, in increasing job ID order. A starting maximum ID and processing budget bound the run. Each SELECT releases its connection before inference. The initial eligible count is a point-in-time measurement; concurrent changes can affect subsequent batches.
3. Validate the entire batch, then update in one short transaction. Each write checks the captured ID, content hash and previous model identity, current activity, and continued eligibility. A failed condition increments deferred. Writes set only embedding, embedded_hash and embedding_model. Ingestion timestamps, job IDs and historical references survive.
4. A failed batch stops the run, rolls back that batch and reports a nonzero CLI exit. Earlier committed batches remain usable. Rerunning selects pending rows again. The optional limit bounds attempted versioned jobs; rows beyond the limit remain for a future run. Multiple runs can duplicate inference on the same input but the conditional update protects the stored result.

## Observed checks

| Disposable fake-client scenario | Recorded inputs and outcome |
|---|---|
| Initial import | C3 ingested three jobs. Three ordered inputs produced three stored vectors in batches of two and one. Hashes and model identities matched. |
| Identical repeat | Zero inputs, zero eligible jobs, identical stored state. |
| One title changed through C3 | One input for the changed job. The two untouched jobs preserved their vectors and metadata. |
| Model change | Switching from fake-v1 to fake-v2 generated three inputs and three successful writes. |
| Incomplete state | Clearing one embedded hash and a different vector produced two calls on two rows across bounded runs. An inactive stale job was skipped, then processed after C3 reactivation. The match-event relationship remained valid. |
| Failure and retry | A zero vector and a simulated inference exception each failed a one-row batch. The prior vector, hash and model survived. C3 changed the title during another inference call; its stale result was deferred. The next run made one input for the newer version and persisted its matching hash. |

## Real model smoke verification

The live test ingested the first three postings of the approved local C3 sample into a disposable database. With two OpenMP threads and batch size two, it stored three vectors of 384 finite components. All three retrieved norms were within 0.00001 of one. All embedded hashes and model identities matched. A second fresh client found zero eligible jobs and recorded zero inference time.

| Cold-cache smoke measurement | Observed |
|---|---:|
| Hugging Face snapshot retrieval and cache setup | 9.395 s |
| Library import and local model initialization after retrieval | 4.036 s |
| Encoder inference across two batches | 0.381 s |
| Test-process peak resident memory, including pytest and libraries | 571,224 KiB |
| Safetensors weights file | 90,868,376 bytes |

Docker reported 16 CPUs and 7.39 GiB memory. Baseline host free space was about 43 GiB on C: and 135 GiB on F:. The container overlay reported 945 GiB available virtually. The Linux Python 3.12 build used the official CPU wheel index and the approved embeddings dependency group. The model download is separate from the image build. These smoke measurements do not establish retrieval quality, throughput at scale, or the best batch size for other machines. [PyTorch distributions](https://pytorch.org/get-started/previous-versions/) · [Sentence Transformers release](https://pypi.org/project/sentence-transformers/5.1.2/)

## Reproduction

Use the Docker setup, C3 preparation and cache mount commands in the [README](../README.md#run-embeddings). To run just the isolated live check with timings, use the same full-suite command with `pytest -qs tests/integration/test_embeddings_live.py`. A warm cache changes the retrieval time. The fake tests require only the normal Docker application and database. The real model and Kaggle files stay under ignored data/. The clean-clone suite explicitly skips the two optional resource-dependent tests.

## Final checks

- C3 baseline with the Kaggle sample: 19 passed in 38.07 s at commit 0556935.
- Offline suite with no model or dataset mount: 28 passed and 2 explicitly skipped in 8.62 s. The skipped checks were C3 scale and C4 real-model smoke.
- Full suite with the approved sample and locally cached weights in offline mode: 30 passed in 46.85 s. One existing Starlette TestClient deprecation warning remained. The initial cold download also emitted an upstream hf_xet deprecation warning.
- Ruff lint and formatting passed. Alembic remained at 0002_create_core_schema and found no model/schema changes. The host health endpoint returned HTTP 200.
- PyTorch reported 2.9.1+cpu and no CUDA runtime. Sentence Transformers reported 5.1.2 and Transformers reported 4.57.6. pip check found no broken requirements.
- The normal CLI found zero eligible development jobs, embedded zero, and spent zero time loading the model. Final SQL queries found zero development jobs and zero remaining disposable databases.
