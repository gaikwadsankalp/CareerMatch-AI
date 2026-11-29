import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.search import get_embedding_client, get_session
from app.db.models import Job
from app.main import app
from app.schemas.search import SearchFilters, SearchRequest, SearchResponse
from app.services import retrieval
from app.services.retrieval import lexical_search, vector_search


class Probe:
    model_id = "fixture"
    dimension = 384

    def embed(self, texts):
        return [[1, 0] + [0] * 382 for _ in texts]


@pytest.fixture(scope="module")
def corpus(disposable_database, migrate_database):
    db = disposable_database
    migrate_database(db, "upgrade", "head")
    common = dict(
        location="Boston",
        work_type="Full-time",
        seniority="Senior",
        skills=["SQL", "ETL"],
        salary_min=100000,
        salary_max=150000,
        content_hash="a" * 64,
        embedded_hash="a" * 64,
        embedding_model="fixture",
        embedding=[0, 1] + [0] * 382,
    )
    with Session(db) as s:
        for name, title, extra in [
            ("exact", "Kubernetes", {}),
            ("body", "Operations", {"description": "kubernetes"}),
            ("semantic", "Platform", {"embedding": [1, 0] + [0] * 382}),
            ("inactive", "Kubernetes", {"is_active": False}),
            ("missing", "Kubernetes", {"embedding": None}),
            ("stale", "Kubernetes", {"embedded_hash": "b" * 64}),
            ("wrong", "Kubernetes", {"embedding_model": "other"}),
            ("unknown", "Unknown", {"location": None, "skills": None, "salary_min": None}),
        ]:
            s.add(Job(source_id=name, title=title, **{**common, **extra}))
        for i in range(55):
            s.add(
                Job(
                    source_id=f"other-{i}",
                    title="Kubernetes Kubernetes Kubernetes",
                    **{**common, "location": "Elsewhere", "embedding": [1, 0] + [0] * 382},
                )
            )
        s.add(Job(source_id="rare", title="Kubernetes", **{**common, "location": "Rare"}))
        s.commit()
    return db


def test_components(corpus):
    filters = SearchFilters(location="Boston")
    with Session(corpus) as s:
        lex = lexical_search(s, "Kubernetes", filters)
        ids = [r["source_id"] for r in lex]
        assert ids[0] == "exact" and ids[-1] == "body"
        assert set(ids) == {"exact", "body", "missing", "stale", "wrong"}
        assert not lexical_search(s, "the and", filters)
        assert not lexical_search(s, "unfindable", filters)
    with Session(corpus) as s:
        sem = vector_search(s, "anything", filters, Probe())
        assert [r["source_id"] for r in sem] == ["semantic", "exact", "body"]
    with Session(corpus) as s:
        assert len(lexical_search(s, "kubernetes", SearchFilters())) == 50
        assert lexical_search(s, "Unknown", SearchFilters())
        for restricted in (
            SearchFilters(salary_min=1),
            SearchFilters(required_skills=["SQL"]),
            SearchFilters(location="Boston"),
        ):
            assert lexical_search(s, "Unknown", restricted) == []
    with Session(corpus) as s:
        assert len(vector_search(s, "q", SearchFilters(), Probe())) == 50
    rare = SearchFilters(location="Rare")
    with Session(corpus) as s:
        assert [r["source_id"] for r in lexical_search(s, "kubernetes", rare)] == ["rare"]
    with Session(corpus) as s:
        assert [r["source_id"] for r in vector_search(s, "q", rare, Probe())] == ["rare"]


def test_consistent_snapshot(corpus, monkeypatch):
    original = retrieval.lexical_search
    request = SearchRequest(query="Kubernetes", filters=SearchFilters(location="Rare"))

    def deactivate_after_lexical(session, query, filters, *, constraints):
        hits = original(session, query, filters, constraints=constraints)
        with corpus.begin() as writer:
            writer.execute(update(Job).where(Job.source_id == "rare").values(is_active=False))
        return hits

    monkeypatch.setattr(retrieval, "lexical_search", deactivate_after_lexical)
    try:
        with Session(corpus) as session:

            class CheckingProbe(Probe):
                def embed(self, texts):
                    assert not session.in_transaction()
                    return super().embed(texts)

            (first,) = retrieval.hybrid_search(session, request, CheckingProbe())
            assert first.lexical_rank == first.semantic_rank == 1
        with Session(corpus) as session:
            assert retrieval.hybrid_search(session, request, Probe()) == []
    finally:
        with corpus.begin() as writer:
            writer.execute(update(Job).where(Job.source_id == "rare").values(is_active=True))


def test_endpoint(corpus):
    probe = Probe()

    def session():
        with Session(corpus) as s:
            yield s

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_embedding_client] = lambda: probe
    try:
        with TestClient(app) as client:

            def post(**kwargs):
                return client.post("/v1/search", json={"query": "Kubernetes", **kwargs})

            target = dict(
                location="Boston",
                work_type="Full-time",
                seniority="Senior",
                salary_min=100000,
                salary_max=150000,
                required_skills=["ETL", "SQL"],
            )
            res = post(filters=target, limit=3)
            assert res.status_code == 200
            results = SearchResponse.model_validate(res.json()).results
            assert set(res.json()["results"][0]) == set(type(results[0]).model_fields)
            assert len({r.id for r in results}) == len(results) == 3
            assert results[0].source_id == "exact"
            assert results[0].score == 1 / 61 + 1 / 62
            assert res.json() == post(filters=target, limit=3).json()
            assert all(r.location == "Boston" for r in results)
            for k, v in [
                ("location", "Missing"),
                ("work_type", "missing"),
                ("seniority", "missing"),
                ("salary_min", 110000),
                ("salary_max", 140000),
                ("required_skills", ["ETL", "x"]),
            ]:
                out = post(filters={**target, k: v})
                assert out.status_code == 200 and out.json() == {"results": []}
            assert post(query="select 'jobs'; --").status_code == 200
            assert post(query="   ").status_code == 422
            assert post(use_preferences=True).json()["detail"]["code"] == "user_context_required"
            assert post(use_preferences=True).status_code == 401
            probe.embed = lambda texts: [[1]]
            assert post().status_code == 503
            probe.dimension = 128
            assert post().status_code == 503

            def fail(texts):
                raise RuntimeError("private detail")

            probe.dimension = 384
            probe.embed = fail
            assert post().json() == {"detail": {"code": "embedding_unavailable"}}

            class BrokenSession:
                def execute(self, *args):
                    raise SQLAlchemyError("private detail")

            app.dependency_overrides[get_session] = BrokenSession
            probe.embed = Probe().embed
            unavailable = post()
            assert unavailable.status_code == 503
            assert unavailable.json() == {"detail": {"code": "retrieval_unavailable"}}
            assert client.get("/healthz").status_code == 200
        with Session(corpus) as s:
            assert s.scalar(select(Job.id).limit(1))
    finally:
        app.dependency_overrides.pop(get_session)
        app.dependency_overrides.pop(get_embedding_client)
