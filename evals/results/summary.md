# CareerMatch evaluation results

Run `python -m evals` or `make eval` from the project root. All timings are local observations.

## synthetic

Original fictional postings with exhaustive fixture grades.
12 postings, 12 current embeddings. 65 pooled case–candidate pairs.
8/10 cases scored. Exclusions: {"empty": 1, "unsupported": 1}.

| Retrieval configuration | Recall@5 | Recall@10 | nDCG@5 | nDCG@10 |
|---|---:|---:|---:|---:|
| full_text | 0.5833 | 0.5833 | 0.6888 | 0.6888 |
| semantic | 0.8125 | 1.0000 | 0.9345 | 0.9605 |
| hybrid_rrf | 0.8125 | 1.0000 | 0.9453 | 0.9714 |
| personalized | 0.7708 | 1.0000 | 0.9402 | 0.9710 |

## agent

Offline FakeLLM completed 13/13 turns.
Schema-valid responses: 11 of 11 expected, including 10 on the first attempt.
Tool sequences: 13/13.
Correct preference snapshots: 13/13.
Invalid IDs: 0/15. Hard violations: 0. Invalid source quotes: 0/15.

| Tool | Calls | Median local ms |
|---|---:|---:|
| search_jobs | 8 | 3942.5 |
| update_preferences | 4 | 14 |
| get_job_details | 3 | 11 |

## historical

Historical postings with pooled local human review.
20000 postings, 20000 current embeddings. 883 pooled case–candidate pairs.
0/50 cases scored. Exclusions: {"awaiting_human_review": 48, "empty": 1, "unsupported": 1}.

| Retrieval configuration | Recall@5 | Recall@10 | nDCG@5 | nDCG@10 |
|---|---:|---:|---:|---:|
| full_text | — | — | — | — |
| semantic | — | — | — | — |
| hybrid_rrf | — | — | — | — |
| personalized | — | — | — | — |
