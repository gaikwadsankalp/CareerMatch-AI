from sqlalchemy.orm import Session

from app.db.models import Job, User
from app.schemas.search import SearchRequest
from app.services.memory import save_preferences
from app.services.ranking import hard_conditions, personalized_search
from app.services.retrieval import _snapshot, hybrid_search, lexical_search, vector_search
from evals.cases import load_cases
from evals.fixtures import seed
from evals.run_retrieval import CASES, compare
from tests.embedding_fake import FakeClient


def test_four_rankings_match_production_with_stale_embedding(disposable_database, migrate_database):
    database = disposable_database
    migrate_database(database, "upgrade", "head")
    client = FakeClient()
    seed(database, client)
    case = next(
        c
        for c in load_cases(CASES / "synthetic.jsonl", "synthetic")
        if c.case_id == "permanent-java"
    )
    with Session(database) as session, session.begin():
        session.get(Job, 1).embedded_hash = None
        user = User(api_key_hash="disposable-evaluation")
        session.add(user)
        session.flush()
        user_id = user.id
    with Session(database) as session:
        save_preferences(session, user_id, case.preferences)
    with Session(database) as session:
        _snapshot(session)
        orders, _, _, violations, bad_quotes = compare(session, case, client)
    constraints = hard_conditions(case.preferences)
    request = SearchRequest(query=case.query, filters=case.filters, limit=10)
    with Session(database) as session:
        lex = lexical_search(session, case.query, case.filters, constraints=constraints)
        assert orders["full_text"] == [r["source_id"] for r in lex[:10]]
    with Session(database) as session:
        vec = vector_search(session, case.query, case.filters, client, constraints=constraints)
        assert orders["semantic"] == [r["source_id"] for r in vec[:10]]
    with Session(database) as session:
        fused = hybrid_search(session, request, client, constraints=constraints)
        assert orders["hybrid_rrf"] == [r.source_id for r in fused]
    with Session(database) as session:
        personalized = personalized_search(session, request, client, user_id)
        assert orders["personalized"] == [r.source_id for r in personalized.results]
    assert "fixture:1" in orders["full_text"]
    assert "fixture:1" not in orders["semantic"]
    assert violations == bad_quotes == 0
