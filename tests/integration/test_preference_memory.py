from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.prefs import get_session, trusted_user_id
from app.db.models import PreferenceVersion, User
from app.main import app
from app.schemas.preferences import PreferencePatch, Preferences
from app.services.memory import UnknownUser, get_latest, patch_preferences, save_preferences


@pytest.fixture(scope="module")
def database(disposable_database, migrate_database):
    migrate_database(disposable_database, "upgrade", "head")
    return disposable_database


@pytest.fixture
def user_id(database):
    with Session(database) as session, session.begin():
        user = User(api_key_hash="disposable-test-value")
        session.add(user)
        session.flush()
        return user.id


def history(database, user_id):
    with Session(database) as session:
        return session.execute(
            select(PreferenceVersion.version, PreferenceVersion.prefs)
            .where(PreferenceVersion.user_id == user_id)
            .order_by(PreferenceVersion.version)
        ).all()


def test_versions_and_atomic_patch(database, user_id):
    initial = Preferences(roles=["Backend"], remote=True, locations=["Pune"], min_salary=85000.50)
    with Session(database) as session:
        default = get_latest(session, user_id)
        assert (default.version, default.preferences) == (0, Preferences())
        assert history(database, user_id) == []
        assert save_preferences(session, user_id, initial).version == 1
        assert save_preferences(session, user_id, initial).version == 2
    with Session(database) as session:
        changed = patch_preferences(
            session, user_id, PreferencePatch(locations=[], remote=None, roles=["Engineer"])
        )
        assert changed.version == 3
        assert changed.preferences == Preferences(roles=["Engineer"], min_salary=85000.50)
        with pytest.raises(ValidationError):
            patch_preferences(
                session,
                user_id,
                PreferencePatch(dealbreakers=[{"field": "role", "value": "Engineer"}]),
            )
        assert get_latest(session, user_id) == changed
    assert history(database, user_id) == [
        (1, initial.model_dump(mode="json")),
        (2, initial.model_dump(mode="json")),
        (3, changed.preferences.model_dump(mode="json")),
    ]


def test_constraint_failure_rolls_back(database, user_id):
    def duplicate(session, context, instances):
        (pending,) = session.new
        session.add(PreferenceVersion(user_id=user_id, version=pending.version, prefs={}))

    with Session(database) as session:
        event.listen(session, "before_flush", duplicate, once=True)
        with pytest.raises(IntegrityError):
            save_preferences(session, user_id, Preferences())
        assert history(database, user_id) == []
        assert save_preferences(session, user_id, Preferences()).version == 1


def test_unknown_user(database):
    unknown = uuid4()
    with Session(database) as session:
        with pytest.raises(UnknownUser):
            get_latest(session, unknown)
        with pytest.raises(UnknownUser):
            save_preferences(session, unknown, Preferences())
        assert session.get(User, unknown) is None
    assert history(database, unknown) == []


def test_concurrent_patches(database, user_id):
    initial = Preferences(roles=["Engineer"])
    with Session(database) as session:
        assert save_preferences(session, user_id, initial).version == 1
    changes = [
        {"locations": ["Pune"]},
        {"remote": True},
        {"min_salary": 90000},
        {"must_have_skills": ["Python"]},
        {"nice_to_have": [{"field": "skill", "value": "SQL"}]},
    ]
    ready = Barrier(len(changes))

    def write(change):
        with database.connect() as connection, Session(connection) as session:
            ready.wait(timeout=15)
            snapshot = patch_preferences(session, user_id, PreferencePatch(**change))
            return snapshot.version, change

    with ThreadPoolExecutor(max_workers=len(changes)) as executor:
        committed = sorted(executor.map(write, changes))
    assert [v for v, _ in committed] == list(range(2, 7))
    expected = initial.model_dump(mode="json")
    snapshots = [(1, expected.copy())]
    for version, change in committed:
        expected.update(change)
        snapshots.append((version, expected.copy()))
    assert history(database, user_id) == snapshots
    with Session(database) as session:
        final = get_latest(session, user_id)
        assert final.version == 6 and final.preferences.model_dump() == expected


def test_api_and_isolation(database, user_id, monkeypatch):
    def db():
        with Session(database) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, db)
    with TestClient(app) as client:
        path = "/v1/preferences"
        labels = {"roles": ["Backend"], "remote": True}
        identity = {"X-User-ID": str(user_id)}
        for response in (
            client.get(path),
            client.get(path, headers=identity, params={"user_id": str(user_id)}),
            client.put(path, json=labels, headers=identity),
        ):
            assert response.status_code == 401
        assert history(database, user_id) == []
        monkeypatch.setitem(app.dependency_overrides, trusted_user_id, lambda: user_id)
        assert client.get(path).json() == {"version": 0, "preferences": Preferences().model_dump()}
        first = client.put(path, json=labels)
        assert first.status_code == 200 and first.json()["version"] == 1
        second = client.put(path, json={"locations": ["Boston"]})
        expected = {"version": 2, "preferences": Preferences(locations=["Boston"]).model_dump()}
        assert second.status_code == 200 and second.json() == expected
        for invalid in (
            {"user_id": str(user_id)},
            {"remote": "yes"},
            {"locations": ["Boston"], "dealbreakers": [{"field": "location", "value": "Boston"}]},
        ):
            assert client.put(path, json=invalid).status_code == 422
        assert client.get(path).json() == expected
        overflowing = client.put(
            path, content='{"min_salary":1e999}', headers={"Content-Type": "application/json"}
        )
        assert overflowing.status_code == 422
        assert all("input" not in error for error in overflowing.json()["detail"])
        assert history(database, user_id) == [
            (1, Preferences(**labels).model_dump()),
            (2, expected["preferences"]),
        ]
        with Session(database) as session, session.begin():
            other = User(api_key_hash="another-disposable-value")
            session.add(other)
            session.flush()
            other_id = other.id
        monkeypatch.setitem(app.dependency_overrides, trusted_user_id, lambda: other_id)
        assert client.get(path, headers=identity).json()["version"] == 0
        independent = client.put(
            path, json={"remote": False}, headers=identity, params={"user_id": str(user_id)}
        )
        assert independent.json() == {
            "version": 1,
            "preferences": Preferences(remote=False).model_dump(),
        }
        assert client.get(path, headers=identity).json() == independent.json()
        assert len(history(database, user_id)) == 2
        monkeypatch.setitem(app.dependency_overrides, trusted_user_id, uuid4)
        assert client.get(path).status_code == client.put(path, json={}).status_code == 404


def test_unreadable_stored_snapshot(database, user_id, monkeypatch):
    with Session(database) as session, session.begin():
        session.add(PreferenceVersion(user_id=user_id, version=1, prefs={"remote": "invalid"}))

    def db():
        with Session(database) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, trusted_user_id, lambda: user_id)
    monkeypatch.setitem(app.dependency_overrides, get_session, db)
    with TestClient(app) as client:
        for result in (client.get("/v1/preferences"), client.put("/v1/preferences", json={})):
            assert result.status_code == 503
            assert result.json() == {"detail": {"code": "preferences_unavailable"}}
    assert history(database, user_id) == [(1, {"remote": "invalid"})]
