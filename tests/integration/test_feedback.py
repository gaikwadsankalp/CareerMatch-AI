import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_session
from app.api.limits import RateLimiter, RateSettings, get_limiter
from app.db.models import Feedback, MatchEvent
from app.main import app
from tests.integration import test_chat_api as chat

client = chat.client
database = chat.database


def matches(client, headers):
    response = client.post(
        "/v1/search",
        headers=headers,
        json={"query": "Java", "use_preferences": True, "record_matches": True},
    )
    assert response.status_code == 200
    return response.json()["results"]


def test_feedback_ownership_and_duplicates(client, database):
    _, ordinary_auth = chat.provision(client)
    ordinary = client.post(
        "/v1/search",
        headers=ordinary_auth,
        json={"query": "Java", "use_preferences": True},
    )
    assert ordinary.status_code == 200
    assert "match_event_id" not in ordinary.json()["results"][0]
    unrecorded = client.post(
        "/v1/search",
        headers=ordinary_auth,
        json={"query": "Java", "use_preferences": True, "record_matches": False},
    )
    assert "match_event_id" not in unrecorded.json()["results"][0]
    owner, headers = chat.provision(client)
    _, other = chat.provision(client)
    rows = matches(client, headers)
    for row, rating in zip(rows, [1, -1], strict=True):
        payload = {
            "match_event_id": row["match_event_id"],
            "rating": rating,
            "note": "  Useful context  ",
        }
        for auth, code in (({}, 401), (other, 404)):
            assert client.post("/v1/feedback", headers=auth, json=payload).status_code == code
        assert (
            client.post(
                "/v1/feedback", headers=headers, json={**payload, "match_event_id": 2**62}
            ).status_code
            == 404
        )
        saved = client.post("/v1/feedback", headers=headers, json=payload)
        assert saved.status_code == 201
        assert client.post("/v1/feedback", headers=headers, json=payload).status_code == 409
        with Session(database) as s:
            match = s.get(MatchEvent, payload["match_event_id"])
            assert (match.user_id, match.job_id, match.rank, match.score) == (
                owner,
                row["id"],
                row["rank"],
                row["personalized_score"],
            )
            fb = s.get(Feedback, saved.json()["id"])
            assert (fb.match_event_id, fb.rating, fb.note) == (match.id, rating, "Useful context")


@pytest.mark.parametrize(
    "invalid",
    [
        {"rating": 0},
        {"rating": 2},
        {"rating": True},
        {"rating": "1"},
        {"note": " "},
        {"note": "x" * 501},
        {"note": "bad\u0000note"},
        {"match_event_id": -1},
        {"match_event_id": 2**63},
        {"extra": "ignored"},
    ],
)
def test_invalid_feedback(client, invalid):
    _, headers = chat.provision(client)
    assert (
        client.post(
            "/v1/feedback", headers=headers, json={"match_event_id": 1, "rating": 1, **invalid}
        ).status_code
        == 422
    )


def test_feedback_rollback_and_limit(client, database, monkeypatch):
    _, auth = chat.provision(client)
    item = matches(client, auth)[0]["match_event_id"]
    payload = {"match_event_id": item, "rating": 1}

    def session():
        with Session(database) as s:

            def interrupt(*args):
                raise SQLAlchemyError("private persistence detail")

            event.listen(s, "after_flush_postexec", interrupt)
            yield s

    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, get_session, session)
        response = client.post("/v1/feedback", headers=auth, json=payload)
        assert response.status_code == 503 and "private persistence detail" not in response.text
    with Session(database) as s:
        assert (
            s.scalar(
                select(func.count()).select_from(Feedback).where(Feedback.match_event_id == item)
            )
            == 0
        )
    limiter = RateLimiter(RateSettings(authenticated=1))
    monkeypatch.setitem(app.dependency_overrides, get_limiter, lambda: limiter)
    assert client.post("/v1/feedback", headers=auth, json=payload).status_code == 201
    rejected = client.post("/v1/feedback", headers=auth, json=payload)
    assert rejected.status_code == 429 and int(rejected.headers["Retry-After"]) > 0
