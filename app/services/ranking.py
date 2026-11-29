"""SQL eligibility, deterministic reranking and exact-source evidence for personalized search."""

import math
import re
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Job
from app.schemas.preferences import Preferences
from app.schemas.search import (
    MAX_QUOTE_LENGTH,
    EvidenceQuote,
    FeatureContributions,
    PersonalizedResponse,
    Recommendation,
    SearchRequest,
    SearchResult,
    UnitScore,
)
from app.services.embeddings import EmbeddingClient
from app.services.memory import get_latest
from app.services.retrieval import CANDIDATE_DEPTH, RRF_K, hybrid_search


class RankingWeights(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    hybrid: UnitScore = Field(default=0.60, gt=0)
    role: UnitScore = 0.15
    location: UnitScore = 0.10
    nice_to_have: UnitScore = 0.15

    @model_validator(mode="after")
    def check_total(self):
        if not math.isclose(math.fsum(self.model_dump().values()), 1.0, rel_tol=0, abs_tol=1e-12):
            raise ValueError("ranking weights must sum to one")
        return self


WEIGHTS = RankingWeights()
RRF_MAX = 2 / (RRF_K + 1)
_COLUMNS = {
    "role": Job.title,
    "location": Job.location,
    "work_type": Job.work_type,
    "seniority": Job.seniority,
}


class UnsupportedRemote(Exception):
    pass


def hard_conditions(prefs: Preferences):
    if prefs.remote is not None:
        raise UnsupportedRemote
    conditions = []
    if prefs.min_salary is not None:
        conditions.append(Job.salary_min >= Decimal(str(prefs.min_salary)))
    if prefs.must_have_skills:
        conditions.append(Job.skills.contains(prefs.must_have_skills))
    excluded = defaultdict(list)
    for term in prefs.dealbreakers:
        excluded[term.field].append(term.value)
    for field, values in excluded.items():
        if field == "skill":
            conditions.extend(
                (
                    func.array_position(Job.skills, None).is_(None),
                    ~Job.skills.overlap(values),
                )
            )
        else:
            # SQL NULL comparisons cannot establish that a job avoids the excluded labels.
            conditions.append(_COLUMNS[field].not_in(values))
    return tuple(conditions)


def _contributions(job, prefs):
    features = {"hybrid": job.score / RRF_MAX}
    if prefs.roles:
        features["role"] = float(job.title in prefs.roles)
    if prefs.locations:
        features["location"] = float(job.location in prefs.locations)
    if prefs.nice_to_have:
        values = {
            "role": job.title,
            "location": job.location,
            "work_type": job.work_type,
            "seniority": job.seniority,
        }
        matches = sum(
            term.value in (job.skills or [])
            if term.field == "skill"
            else values[term.field] == term.value
            for term in prefs.nice_to_have
        )
        features["nice_to_have"] = matches / len(prefs.nice_to_have)
    weights = WEIGHTS.model_dump()
    active_weight = math.fsum(weights[k] for k in features)
    return FeatureContributions(
        **{k: weights[k] * features[k] / active_weight if k in features else None for k in weights}
    )


def validate_evidence(evidence: EvidenceQuote, title: str, description: str | None) -> bool:
    source = title if evidence.source == "title" else description
    return bool(
        source
        and evidence.quote.strip()
        and len(evidence.quote) <= MAX_QUOTE_LENGTH
        and evidence.quote in source
    )


def select_evidence(title: str, description: str | None, query: str, prefs: Preferences):
    terms = dict.fromkeys(
        [
            *query.split(),
            *prefs.roles,
            *prefs.must_have_skills,
            *(t.value for t in prefs.nice_to_have),
        ]
    )
    pattern = "|".join(re.escape(term) for term in terms if 1 < len(term) <= MAX_QUOTE_LENGTH)
    matcher = re.compile(pattern, re.IGNORECASE) if pattern else None
    fallback = None
    for source, content in (("title", title), ("description", description)):
        for line in (content or "").splitlines():
            if not line.strip():
                continue
            if fallback is None:
                fallback = EvidenceQuote(source=source, quote=line.strip()[:MAX_QUOTE_LENGTH])
            if matcher and (hit := matcher.search(line)):
                start = max(0, hit.start() - min(40, MAX_QUOTE_LENGTH - len(hit.group())))
                return EvidenceQuote(
                    source=source, quote=line[start : start + MAX_QUOTE_LENGTH].strip()
                )
    return fallback


def rank_candidates(
    candidates: list[SearchResult],
    descriptions: dict[int, str | None],
    query: str,
    prefs: Preferences,
    version: int,
    limit: int,
) -> list[Recommendation]:
    if len(candidates) > CANDIDATE_DEPTH or not 1 <= limit <= CANDIDATE_DEPTH:
        raise ValueError("ranking requires at most 50 candidates and a limit of 1 through 50")
    scored = []
    for base_rank, job in enumerate(candidates):
        parts = _contributions(job, prefs)
        score = math.fsum(parts.model_dump(exclude_none=True).values())
        scored.append((score, base_rank, job, parts))
    scored.sort(key=lambda row: (-row[0], row[1], row[2].id))
    results = []
    for rank, (score, _, job, parts) in enumerate(scored[:limit], 1):
        description = descriptions.get(job.id)
        quote = select_evidence(job.title, description, query, prefs)
        if quote is not None and validate_evidence(quote, job.title, description):
            reason = f"The posting’s {quote.source} includes “{quote.quote}”."
            evidence = [quote]
        else:
            reason = "The posting passed the eligibility filters. No text excerpt is available."
            evidence = []
        results.append(
            Recommendation(
                **job.model_dump(),
                preference_version=version,
                rank=rank,
                personalized_score=score,
                contributions=parts,
                reason=reason,
                evidence=evidence,
            )
        )
    return results


def personalized_search(
    session: Session, request: SearchRequest, client: EmbeddingClient, user_id: UUID
) -> PersonalizedResponse:
    snapshot = get_latest(session, user_id)
    conditions = hard_conditions(snapshot.preferences)
    candidates = hybrid_search(
        session,
        request.model_copy(update={"limit": CANDIDATE_DEPTH}),
        client,
        constraints=conditions,
    )
    # Read evidence text from the same repeatable-read snapshot as both candidate lists.
    descriptions = (
        dict(
            session.execute(
                select(Job.id, Job.description).where(Job.id.in_([r.id for r in candidates]))
            ).all()
        )
        if candidates
        else {}
    )
    results = rank_candidates(
        candidates,
        descriptions,
        request.query,
        snapshot.preferences,
        snapshot.version,
        request.limit,
    )
    return PersonalizedResponse(preference_version=snapshot.version, results=results)
