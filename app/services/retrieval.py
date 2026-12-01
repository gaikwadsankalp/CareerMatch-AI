"""Bounded candidate retrieval for non-personalized job search."""

from collections import defaultdict
from threading import Lock

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.models import Job
from app.observability import observed
from app.schemas.search import MAX_RESULTS, SearchFilters, SearchRequest, SearchResult
from app.services.embeddings import DIMENSION, EmbeddingClient, EmbeddingUnavailable, unit_vectors

CANDIDATE_DEPTH = MAX_RESULTS
RRF_K = 60
_INPUT_LOCK = Lock()
_FIELDS = (
    Job.id,
    Job.source_id,
    Job.title,
    Job.company,
    Job.location,
    Job.work_type,
    Job.seniority,
    Job.salary_min,
    Job.salary_max,
    Job.skills,
)


def reciprocal_rank_fusion(lexical, semantic):
    scores = defaultdict(float)
    for ranking in (lexical, semantic):
        for rank, job_id in enumerate(dict.fromkeys(ranking), 1):
            scores[job_id] += 1 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


def _conditions(filters):
    conditions = [Job.is_active]
    for column, value in (
        (Job.location, filters.location),
        (Job.work_type, filters.work_type),
        (Job.seniority, filters.seniority),
    ):
        if value is not None:
            conditions.append(column == value)
    if filters.salary_min is not None:
        conditions.append(Job.salary_min >= filters.salary_min)
    if filters.salary_max is not None:
        conditions.append(Job.salary_max <= filters.salary_max)
    if filters.required_skills:
        conditions.append(Job.skills.contains(filters.required_skills))
    return conditions


def lexical_statement(query, filters, constraints=()):
    terms = func.plainto_tsquery("english", query)
    rank = func.ts_rank_cd(Job.fts, terms).label("lexical_score")
    return (
        select(*_FIELDS, rank)
        .where(*_conditions(filters), *constraints, Job.fts.bool_op("@@")(terms))
        .order_by(rank.desc(), Job.id)
        .limit(CANDIDATE_DEPTH)
    )


def lexical_search(session: Session, query: str, filters: SearchFilters, *, constraints=()):
    return session.execute(lexical_statement(query, filters, constraints)).mappings().all()


@observed("embedding.query")
def query_vector(query: str, client: EmbeddingClient):
    try:
        if client.dimension != DIMENSION or not client.model_id:
            raise ValueError("incompatible encoder")
        # Bound CPU inference and protect lazy initialization of the per-process model.
        with _INPUT_LOCK:
            return unit_vectors(client.embed([query]), 1)[0]
    except Exception as exc:
        raise EmbeddingUnavailable from exc


def vector_statement(vector, model_id, filters, constraints=()):
    distance = Job.embedding.cosine_distance(vector).label("distance")
    return (
        select(*_FIELDS, distance)
        .where(
            *_conditions(filters),
            *constraints,
            Job.embedding.is_not(None),
            Job.embedded_hash == Job.content_hash,
            Job.embedding_model == model_id,
        )
        .order_by(distance)
        .limit(CANDIDATE_DEPTH)
    )


def _neighbors(session, vector, model_id, filters, constraints=()):
    session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    stmt = vector_statement(vector, model_id, filters, constraints)
    rows = session.execute(stmt).mappings().all()
    if len(rows) < CANDIDATE_DEPTH:
        # Only pay for exact sorting if additional eligible rows actually exist.
        extra = stmt.with_only_columns(Job.id).order_by(None).offset(len(rows)).limit(1)
        if session.scalar(extra) is not None:
            distance = stmt.selected_columns.distance
            exact = stmt.order_by(None).order_by(distance + 0, Job.id)
            rows = session.execute(exact).mappings().all()
    return sorted(rows, key=lambda row: (row["distance"], row["id"]))


def _snapshot(session):
    session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))


def vector_search(
    session: Session, query: str, filters: SearchFilters, client: EmbeddingClient, *, constraints=()
):
    """Use a fresh session; infer before opening its read snapshot."""
    vector = query_vector(query, client)
    _snapshot(session)
    return _neighbors(session, vector, client.model_id, filters, constraints)


@observed("retrieval.search")
def hybrid_search(
    session: Session, request: SearchRequest, client: EmbeddingClient, *, constraints=()
):
    vector = query_vector(request.query, client)
    _snapshot(session)
    lexical = lexical_search(session, request.query, request.filters, constraints=constraints)
    semantic = _neighbors(session, vector, client.model_id, request.filters, constraints)
    return fuse_candidates(lexical, semantic, request.limit)


def fuse_candidates(lexical, semantic, limit):
    """Combine the two bounded production lists, retaining component ranks and metadata."""
    lex_rank = {r["id"]: i for i, r in enumerate(lexical, 1)}
    sem_rank = {r["id"]: i for i, r in enumerate(semantic, 1)}
    records = {r["id"]: r for r in [*lexical, *semantic]}
    return [
        SearchResult(
            **records[job_id],
            score=score,
            lexical_rank=lex_rank.get(job_id),
            semantic_rank=sem_rank.get(job_id),
        )
        for job_id, score in reciprocal_rank_fusion(lex_rank, sem_rank)[:limit]
    ]
