import random
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.prefs import trusted_user_id
from app.api.search import get_embedding_client, get_session
from app.db.models import Job, PreferenceVersion, User
from app.main import app
from app.schemas.preferences import Preferences
from app.schemas.search import PersonalizedResponse, SearchFilters, SearchRequest
from app.services.memory import save_preferences
from app.services.ranking import UnsupportedRemote, hard_conditions, personalized_search
from app.services.retrieval import lexical_search, vector_search
from tests.integration.test_search_api import Probe


@pytest.fixture(scope="module")
def dataset(disposable_database, migrate_database):
    db = disposable_database
    migrate_database(db, "upgrade", "head")
    with Session(db) as s, s.begin():
        for i in range(100):
            strong = i < 55
            s.add(
                Job(
                    source_id=f"fixture-{i}",
                    title="Java" if strong else ["Engineer", "Analyst"][i % 2],
                    description="Java systems and verified duties.",
                    is_active=i != 99,
                    location="Blocked" if strong else ["Boston", "Pune", None][i % 3],
                    skills=["SQL", "Java"]
                    if strong
                    else [["SQL"], ["JavaScript"], None, []][i % 4],
                    work_type="Contract" if strong else ["Full-time", None, "Contract"][i % 3],
                    seniority="Lead" if strong else ["Senior", None, "Junior"][i % 3],
                    salary_min=100000 if strong else [80000, 99999, 100000, None, 120000][i % 5],
                    salary_max=150000,
                    embedding=([1, 0] if strong else [0, 1]) + [0] * 382,
                    content_hash="a" * 64,
                    embedded_hash="a" * 64,
                    embedding_model="fixture",
                )
            )
        user = User(api_key_hash="ranking-fixture")
        s.add(user)
        s.flush()
        uid = user.id
    return db, uid


def test_before_limits_in_both_paths(dataset):
    db, _ = dataset
    prefs = Preferences(dealbreakers=[{"field": "role", "value": "Java"}])
    conditions = hard_conditions(prefs)
    for method in (lexical_search, vector_search):
        args = (Probe(),) if method == vector_search else ()
        with Session(db) as s:
            baseline = method(s, "Java", SearchFilters(), *args)
            assert len(baseline) == 50 and all(r["title"] == "Java" for r in baseline)
        with Session(db) as s:
            lower = method(s, "Java", SearchFilters(), *args, constraints=conditions)
            assert len(lower) == 44 and all(r["title"] != "Java" for r in lower)


def problems(row, prefs, filters):
    # Independent oracle over fixture columns, including NULL, with literal Python comparisons.
    values = {
        "role": row.title,
        "location": row.location,
        "work_type": row.work_type,
        "seniority": row.seniority,
    }
    forbidden = 0
    for term in prefs.dealbreakers:
        if term.field == "skill":
            forbidden += row.skills is None or term.value in row.skills
        else:
            value = values[term.field]
            forbidden += value is None or value == term.value
    hard = int(not row.is_active)
    for key in ("location", "work_type", "seniority"):
        expected = getattr(filters, key)
        hard += expected is not None and values[key] != expected
    for floor in (prefs.min_salary, filters.salary_min):
        hard += floor is not None and (row.salary_min is None or row.salary_min < floor)
    hard += filters.salary_max is not None and (
        row.salary_max is None or row.salary_max > filters.salary_max
    )
    for skill in prefs.must_have_skills + filters.required_skills:
        hard += row.skills is None or skill not in row.skills
    return forbidden, hard


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("role", "Java"),
        ("location", "Pune"),
        ("skill", "Java"),
        ("seniority", "Lead"),
        ("work_type", "Full-time"),
    ],
)
def test_single_dealbreaker_on_both_lists(dataset, field, value):
    db, _ = dataset
    prefs = Preferences(dealbreakers=[{"field": field, "value": value}])
    filters = SearchFilters()
    with Session(db) as s:
        allowed = {j.id for j in s.scalars(select(Job)) if problems(j, prefs, filters) == (0, 0)}
    for method in (lexical_search, vector_search):
        args = (Probe(),) if method == vector_search else ()
        with Session(db) as s:
            hits = method(s, "Java", filters, *args, constraints=hard_conditions(prefs))
            assert len(hits) == min(50, len(allowed))
            assert all(r["id"] in allowed for r in hits)


def test_randomized_eligibility(dataset):
    db, uid = dataset
    rng = random.Random(71107)
    with Session(db) as s:
        jobs = {j.id: j for j in s.scalars(select(Job))}
        s.expunge_all()
    terms = [
        ("role", "Java"),
        ("location", "Blocked"),
        ("skill", "Java"),
        ("work_type", "Contract"),
        ("seniority", "Lead"),
    ]
    counts = dict(
        generated=0,
        evaluated=0,
        nonempty=0,
        empty=0,
        unsupported=0,
        inspected=0,
        dealbreaker_violations=0,
        other_violations=0,
    )
    seen = set()
    for i in range(120):
        excludes = rng.sample(terms, rng.randrange(1, 6))
        prefs = Preferences(
            dealbreakers=[{"field": f, "value": v} for f, v in excludes],
            must_have_skills=rng.choice([[], ["SQL"], ["JavaScript"]]),
            locations=rng.choice([[], ["Pune"], ["Boston"]]),
            roles=rng.choice([[], ["Engineer"]]),
            min_salary=rng.choice([None, 80000, 100000, 100001, 150001]),
            nice_to_have=rng.choice([[], [{"field": "skill", "value": "SQL"}]]),
            remote=(i % 2 == 0) if i % 17 == 0 else None,
        )
        explicit = SearchFilters(
            location="Blocked" if i % 9 == 0 else None,
            required_skills=["SQL"] if i % 11 == 0 else [],
            salary_min=99999 if i % 7 == 0 else None,
        )
        req = SearchRequest(query="Java", use_preferences=True, limit=50, filters=explicit)
        seen.add(prefs.model_dump_json())
        with Session(db) as s:
            version = save_preferences(s, uid, prefs).version
            counts["generated"] += 1
            if prefs.remote is not None:
                with pytest.raises(UnsupportedRemote):
                    personalized_search(s, req, Probe(), uid)
                counts["unsupported"] += 1
                continue
            response = personalized_search(s, req, Probe(), uid)
        assert response.preference_version == version
        actual = [r.id for r in response.results]
        allowed = {id for id, row in jobs.items() if problems(row, prefs, explicit) == (0, 0)}
        assert len(set(actual)) == len(actual) == min(50, len(allowed))
        for id in actual:
            forbidden, other = problems(jobs[id], prefs, explicit)
            counts["dealbreaker_violations"] += forbidden
            counts["other_violations"] += other
        counts["evaluated"] += 1
        counts["nonempty" if actual else "empty"] += 1
        counts["inspected"] += len(actual)
    print("C7 randomized", counts, "distinct", len(seen))
    assert len(seen) >= 100 and min(counts[k] for k in ("nonempty", "empty", "unsupported")) > 0
    assert counts["dealbreaker_violations"] == counts["other_violations"] == 0


def test_personalized_api(dataset, monkeypatch):
    db, _ = dataset
    with Session(db) as s, s.begin():
        users = [User(api_key_hash="fixture-only") for _ in range(2)]
        s.add_all(users)
        s.flush()
        a, b = [u.id for u in users]
    with Session(db) as s:
        save_preferences(
            s,
            a,
            Preferences(
                roles=["Engineer"], dealbreakers=[{"field": "location", "value": "Blocked"}]
            ),
        )
        save_preferences(s, b, Preferences(locations=["Blocked"]))

    def sessions():
        with Session(db) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    monkeypatch.setitem(app.dependency_overrides, get_embedding_client, Probe)
    with TestClient(app) as client:

        def post(**kw):
            return client.post(
                "/v1/search",
                headers={"X-User-ID": str(b)},
                json={"query": "Java", "limit": 3, "use_preferences": True, **kw},
            )

        assert post().status_code == 401
        ordinary = post(use_preferences=False)
        assert ordinary.status_code == 200 and set(ordinary.json()) == {"results"}
        monkeypatch.setitem(app.dependency_overrides, trusted_user_id, lambda: a)
        out = post()
        assert out.status_code == 200
        response = PersonalizedResponse.model_validate(out.json())
        assert response.preference_version == 1
        assert len(response.results) == 3 and response.results[0].title == "Engineer"
        assert all(r.location not in ("Blocked", None) for r in response.results)
        assert [r.rank for r in response.results] == [1, 2, 3]
        assert post(filters={"location": "Blocked"}).json() == {
            "preference_version": 1,
            "results": [],
        }
        monkeypatch.setitem(app.dependency_overrides, trusted_user_id, lambda: b)
        assert all(r["location"] == "Blocked" for r in post().json()["results"])
        with Session(db) as s:
            save_preferences(s, b, Preferences(remote=False))
        rejected = post()
        assert (
            rejected.status_code == 422
            and rejected.json()["detail"]["code"] == "unsupported_remote_constraint"
        )
        with Session(db) as s:
            history = s.scalars(
                select(PreferenceVersion.prefs)
                .where(PreferenceVersion.user_id == b)
                .order_by(PreferenceVersion.version)
            ).all()
            assert history == [
                Preferences(locations=["Blocked"]).model_dump(),
                Preferences(remote=False).model_dump(),
            ]
        monkeypatch.setitem(app.dependency_overrides, trusted_user_id, uuid4)
        assert post().status_code == 404
