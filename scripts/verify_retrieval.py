"""Reproduce C5's five read-only live checks and populated-corpus query plans."""

import json
import re
from time import perf_counter
from urllib.request import Request, urlopen

from sqlalchemy import func, select, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql.expression import ClauseElement, Executable

from app.db.models import Job
from app.db.session import engine
from app.schemas.search import SearchFilters, SearchRequest
from app.services.embeddings import LocalEmbeddingClient
from app.services.retrieval import (
    hybrid_search,
    lexical_search,
    lexical_statement,
    query_vector,
    vector_search,
    vector_statement,
)

QUERIES = (
    "Kubernetes",
    "Java backend developer",
    "Python API developer",
    "full stack engineer",
    "machine learning engineer",
)


class Explain(Executable, ClauseElement):
    inherit_cache = False

    def __init__(self, statement):
        self.statement = statement


@compiles(Explain, "postgresql")
def explain_sql(element, compiler, **kw):
    return "EXPLAIN (ANALYZE, BUFFERS) " + compiler.process(element.statement, **kw)


def run():
    client = LocalEmbeddingClient()
    client.load()
    print("cache/load seconds", client.cache_seconds, client.load_seconds, flush=True)
    with Session(engine) as session:
        print(
            "total/active/current",
            session.execute(
                select(
                    func.count(),
                    func.count().filter(Job.is_active),
                    func.count().filter(
                        Job.is_active,
                        Job.embedding.is_not(None),
                        Job.embedded_hash == Job.content_hash,
                        Job.embedding_model == client.model_id,
                    ),
                )
            ).one(),
        )
    for query in QUERIES:
        filters = (
            SearchFilters(work_type="Full-time")
            if query == "full stack engineer"
            else SearchFilters()
        )
        req = SearchRequest(query=query, filters=filters)
        start = perf_counter()
        call = Request(
            "http://127.0.0.1:8000/v1/search",
            data=req.model_dump_json().encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(call, timeout=120) as response:
            actual = json.load(response)["results"]
        http_ms = (perf_counter() - start) * 1000
        with Session(engine) as session:
            start = perf_counter()
            lex = lexical_search(session, query, filters)
            lex_ms = (perf_counter() - start) * 1000
        with Session(engine) as session:
            before = client.inference_seconds
            start = perf_counter()
            sem = vector_search(session, query, filters, client)
            sem_ms = (perf_counter() - start) * 1000
            infer_ms = (client.inference_seconds - before) * 1000
        with Session(engine) as session:
            start = perf_counter()
            hybrid = hybrid_search(session, req, client)
            hybrid_ms = (perf_counter() - start) * 1000
        assert [r.id for r in hybrid] == [r["id"] for r in actual]
        assert all(
            filters.work_type is None or r["work_type"] == filters.work_type
            for r in [*lex, *sem, *actual]
        )
        print(
            json.dumps(
                {
                    "query": query,
                    "lex": [(r["id"], r["title"]) for r in lex[:3]],
                    "sem": [(r["id"], r["title"]) for r in sem[:3]],
                    "hybrid": [(r["id"], r["title"]) for r in actual],
                    "ms": {
                        "lex": lex_ms,
                        "sem_including_inference": sem_ms,
                        "inference": infer_ms,
                        "hybrid": hybrid_ms,
                        "http": http_ms,
                    },
                }
            ),
            flush=True,
        )
    filters = SearchFilters(work_type="Full-time", location="Boston, MA")
    vec = query_vector("Kubernetes", client)
    statements = {
        "lexical": lexical_statement("Kubernetes", SearchFilters()),
        "semantic": vector_statement(vec, client.model_id, SearchFilters()),
        "filters": select(Job.id).where(
            Job.is_active, Job.work_type == filters.work_type, Job.location == filters.location
        ),
        "filtered semantic": vector_statement(vec, client.model_id, filters),
    }
    with Session(engine) as session:
        session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        for label, statement in statements.items():
            print(label)
            for line in session.scalars(Explain(statement)):
                print(re.sub(r"'\[[^\]]+\]'::vector", "'[384 coordinates]'::vector", line))
        for term in ["C++", "C#", ".NET", "Node.js", "JS", "the and"]:
            print(term, session.scalar(select(func.plainto_tsquery("english", term))))


if __name__ == "__main__":
    run()
