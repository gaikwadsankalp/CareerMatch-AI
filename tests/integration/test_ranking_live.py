"""Opt-in C7 verification with disposable identities and read-only development job retrieval."""

import json
import os
from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.prefs import trusted_user_id
from app.api.search import get_embedding_client, get_session
from app.db.models import Job, PreferenceVersion, User
from app.db.session import engine
from app.main import app
from app.schemas.preferences import Preferences
from app.schemas.search import SearchRequest
from app.services.embeddings import LocalEmbeddingClient
from app.services.memory import save_preferences
from app.services.ranking import hard_conditions
from app.services.retrieval import hybrid_search


@pytest.mark.skipif(
    os.getenv("C7_LIVE") != "1", reason="requires existing embedded C5 corpus and model cache"
)
def test_real_personalized_search(disposable_database, migrate_database, monkeypatch):
    users_db = disposable_database
    migrate_database(users_db, "upgrade", "head")
    with Session(users_db) as s, s.begin():
        user = User(api_key_hash="disposable-verification")
        s.add(user)
        s.flush()
        user_id = user.id

    def session():
        with Session(engine, binds={User: users_db, PreferenceVersion: users_db}) as s:
            yield s

    encoder = LocalEmbeddingClient()
    monkeypatch.setitem(app.dependency_overrides, get_session, session)
    monkeypatch.setitem(app.dependency_overrides, trusted_user_id, lambda: user_id)
    monkeypatch.setitem(app.dependency_overrides, get_embedding_client, lambda: encoder)
    cases = [
        (
            "Java backend developer",
            Preferences(
                roles=["Java Backend developer"],
                nice_to_have=[{"field": "skill", "value": "Information Technology"}],
            ),
        ),
        ("Python API developer", Preferences(locations=["Boston, MA"])),
        (
            "full stack engineer",
            Preferences(
                roles=["Sr. Full Stack Engineer"],
                dealbreakers=[{"field": "work_type", "value": "Contract"}],
            ),
        ),
        ("machine learning engineer", Preferences(min_salary=120000)),
        ("remote developer", Preferences(remote=True)),
    ]
    with TestClient(app) as client:
        for query, prefs in cases:
            with Session(users_db) as s:
                version = save_preferences(s, user_id, prefs).version
            request = SearchRequest(query=query, limit=50)
            with Session(engine) as s:
                base = hybrid_search(s, request, encoder)
            start = perf_counter()
            result = client.post(
                "/v1/search", json={"query": query, "limit": 5, "use_preferences": True}
            )
            ms = (perf_counter() - start) * 1000
            record = dict(
                query=query,
                version=version,
                base=len(base),
                base_top=[r.id for r in base[:3]],
                ms=round(ms, 2),
                status=result.status_code,
            )
            if prefs.remote is not None:
                assert (
                    result.status_code == 422
                    and result.json()["detail"]["code"] == "unsupported_remote_constraint"
                )
            else:
                assert result.status_code == 200
                body = result.json()
                rows = body["results"]
                assert body["preference_version"] == version and len(rows) == 5
                with Session(engine) as s:
                    eligible = hybrid_search(
                        s, request, encoder, constraints=hard_conditions(prefs)
                    )
                    eligible_ids = [r.id for r in eligible]
                    for row in rows:
                        assert row["id"] in eligible_ids and row["preference_version"] == version
                        source = s.execute(
                            select(
                                Job.title,
                                Job.description,
                                Job.is_active,
                                Job.salary_min,
                                Job.work_type,
                            ).where(Job.id == row["id"])
                        ).one()
                        assert source.is_active
                        if prefs.min_salary is not None:
                            assert (
                                source.salary_min is not None
                                and source.salary_min >= prefs.min_salary
                            )
                        if prefs.dealbreakers:
                            assert source.work_type is not None and source.work_type != "Contract"
                        assert row["evidence"] and all(
                            q["quote"] and q["quote"] in getattr(source, q["source"])
                            for q in row["evidence"]
                        )
                winner = rows[0]
                record.update(
                    eligible=len(eligible_ids),
                    eligible_top=eligible_ids[:3],
                    final=len(rows),
                    top=[r["id"] for r in rows],
                    prior=eligible_ids.index(winner["id"]) + 1,
                    contributions=winner["contributions"],
                    score=winner["personalized_score"],
                    quote=winner["evidence"][0],
                )
            print("C7 live", json.dumps(record), flush=True)
