"""Read all configurations from one repeatable-read, read-only PostgreSQL snapshot."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.db.models import Job
from app.services.ranking import (
    UnsupportedRemote,
    hard_conditions,
    rank_candidates,
    select_evidence,
    validate_evidence,
)
from app.services.retrieval import (
    CANDIDATE_DEPTH,
    _neighbors,
    _snapshot,
    fuse_candidates,
    lexical_search,
    query_vector,
)
from evals.cases import load_cases, read_review
from evals.checks import eligible
from evals.metrics import macro, scores

CONFIGS = ("full_text", "semantic", "hybrid_rrf", "personalized")
CASES = Path(__file__).with_name("cases")


def corpus_state(session, encoder):
    digest = hashlib.sha256()
    count = current = 0
    for row in session.execute(
        select(
            Job.id,
            Job.source_id,
            Job.content_hash,
            Job.embedded_hash,
            Job.embedding_model,
            Job.is_active,
            Job.embedding.is_not(None),
        ).order_by(Job.id)
    ):
        digest.update(json.dumps(list(row), separators=(",", ":")).encode() + b"\n")
        count += 1
        current += bool(
            row.is_active
            and row.content_hash
            and row.content_hash == row.embedded_hash
            and row.embedding_model == encoder.model_id
            and row[-1]
        )
    return {
        "jobs": count,
        "current_embeddings": current,
        "model": encoder.model_id,
        "fingerprint": digest.hexdigest(),
    }


def review_fields(job, case):
    evidence = select_evidence(job.title, job.description, case.query, case.preferences)
    return {
        "source_id": job.source_id,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "work_type": job.work_type,
        "seniority": job.seniority,
        "salary_min": str(job.salary_min) if job.salary_min is not None else None,
        "salary_max": str(job.salary_max) if job.salary_max is not None else None,
        "skills": job.skills,
        "description_excerpt": (job.description or "")[:1600],
        "evidence": evidence.model_dump() if evidence else None,
    }


def compare(session, case, encoder):
    start = perf_counter()
    try:
        constraints = hard_conditions(case.preferences)
    except UnsupportedRemote:
        if case.expected != "unsupported":
            raise
        return {k: [] for k in CONFIGS}, {k: None for k in CONFIGS}, [], 0, 0
    lexical = lexical_search(session, case.query, case.filters, constraints=constraints)
    lex_end = perf_counter()
    vector = query_vector(case.query, encoder)
    semantic = _neighbors(session, vector, encoder.model_id, case.filters, constraints)
    sem_end = perf_counter()
    fused = fuse_candidates(lexical, semantic, CANDIDATE_DEPTH)
    fusion_end = perf_counter()
    pool = {r["id"] for r in [*lexical[:10], *semantic[:10]]} | {r.id for r in fused}
    jobs = {
        j.id: j
        for j in session.scalars(select(Job).options(defer(Job.embedding)).where(Job.id.in_(pool)))
    }
    ranked = rank_candidates(
        fused, {k: j.description for k, j in jobs.items()}, case.query, case.preferences, 1, 10
    )
    orders = dict(
        zip(
            CONFIGS,
            (
                [r["id"] for r in lexical[:10]],
                [r["id"] for r in semantic[:10]],
                [r.id for r in fused[:10]],
                [r.id for r in ranked],
            ),
            strict=True,
        )
    )
    end = perf_counter()
    timings = dict(
        zip(
            CONFIGS,
            [lex_end - start, sem_end - lex_end, fusion_end - start, end - start],
            strict=True,
        )
    )
    union = set().union(*orders.values())
    violations = sum(not eligible(jobs[i], case.preferences, case.filters) for i in union)
    if case.expected == "empty" and union:
        raise ValueError(f"expected empty result in {case.case_id}")
    bad_evidence = sum(
        not r.evidence
        or not all(
            validate_evidence(q, jobs[r.id].title, jobs[r.id].description) for q in r.evidence
        )
        for r in ranked
    )
    # Blind source configuration and rank when presenting jobs to reviewers.
    candidates = sorted(
        (review_fields(jobs[i], case) for i in union),
        key=lambda c: hashlib.sha256((case.case_id + c["source_id"]).encode()).digest(),
    )
    return (
        {name: [jobs[i].source_id for i in ids] for name, ids in orders.items()},
        {name: round(t * 1000, 3) for name, t in timings.items()},
        candidates,
        violations,
        bad_evidence,
    )


def run(database, encoder, dataset, output):
    cases = load_cases(CASES / f"{dataset}.jsonl", dataset)
    rows = []
    reviewed_cases = []
    with Session(database) as session:
        _snapshot(session)
        state = corpus_state(session, encoder)
        if not state["jobs"] or not state["current_embeddings"]:
            raise ValueError("evaluation requires an embedded corpus")
        if dataset == "synthetic":
            source_ids = set(session.scalars(select(Job.source_id)))
            if any(case.judgments.keys() != source_ids for case in cases):
                raise ValueError("synthetic judgments must cover the entire fixture corpus")
        for case in cases:
            orders, ms, candidates, violations, bad_evidence = compare(session, case, encoder)
            if dataset == "historical":
                case = read_review(
                    output / "review" / f"{case.case_id}.json",
                    case,
                    state["fingerprint"],
                    candidates,
                )
                reviewed_cases.append(case.model_dump_json())
            reason = None
            if case.expected != "ranking":
                reason = case.expected
            elif case.status == "unreviewed":
                reason = "awaiting_human_review"
            elif not any(case.judgments.values()):
                reason = "no_positive_judgments"
            rows.append(
                {
                    "case_id": case.case_id,
                    "status": case.status,
                    "excluded": reason,
                    "pool_size": len(candidates),
                    "orders": orders,
                    "ms": ms,
                    "hard_violations": violations,
                    "invalid_evidence": bad_evidence,
                    "scores": {
                        name: None if reason else scores(ids, case.judgments)
                        for name, ids in orders.items()
                    },
                }
            )
    if dataset == "historical":
        target = output / "historical-cases.jsonl"
        temp = target.with_suffix(".tmp")
        temp.write_text("\n".join(reviewed_cases) + "\n", encoding="utf-8")
        temp.replace(target)
    overview = {
        "dataset": dataset,
        "corpus": state,
        "cases": len(rows),
        "evaluated": sum(r["excluded"] is None for r in rows),
        "excluded": dict(Counter(r["excluded"] for r in rows if r["excluded"])),
        "pool_judgments_requested": sum(r["pool_size"] for r in rows),
        "hard_violations": sum(r["hard_violations"] for r in rows),
        "invalid_evidence": sum(r["invalid_evidence"] for r in rows),
        "scores": {
            name: macro(r["scores"][name] for r in rows if r["scores"][name] is not None)
            for name in CONFIGS
        },
    }
    return {"summary": overview, "cases": rows}
