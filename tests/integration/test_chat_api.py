from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Event
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent.llm_client import AgentError, FakeLLM, ModelTurn
from app.agent.tools import ToolContext
from app.api.chat import get_chat_context, get_chat_model
from app.api.dependencies import get_session
from app.api.limits import RateLimiter, RateSettings, get_limiter
from app.api.search import get_embedding_client
from app.api.users import ProvisionedUser
from app.db.models import Conversation, Job, Message, PreferenceVersion, ToolCall, User
from app.main import app
from tests.embedding_fake import FakeClient
from tests.integration.test_agent import call, calls, final, searched


@pytest.fixture(scope="module")
def database(disposable_database, migrate_database):
    migrate_database(disposable_database, "upgrade", "head")
    encoder = FakeClient()
    with Session(disposable_database) as s, s.begin():
        for index, work in enumerate(("Contract", "Full-time"), 1):
            s.add(
                Job(
                    id=index,
                    source_id=f"chat-fixture-{index}",
                    title="Java Engineer",
                    company="Fictional Loom",
                    description="Build Java backend services.",
                    work_type=work,
                    salary_min=110000,
                    skills=["Java"],
                    content_hash="a" * 64,
                    embedded_hash="a" * 64,
                    embedding_model=encoder.model_id,
                    embedding=encoder.embed(["Java backend"])[0],
                )
            )
    return disposable_database


@pytest.fixture
def client(database, monkeypatch):
    def sessions():
        with Session(database) as session:
            yield session

    limiter = RateLimiter(RateSettings())
    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    monkeypatch.setitem(app.dependency_overrides, get_limiter, lambda: limiter)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_chat_context,
        lambda: ToolContext(database.url, database.url, FakeClient),
    )
    monkeypatch.setitem(app.dependency_overrides, get_embedding_client, FakeClient)
    with TestClient(app) as http:
        yield http


def provision(client):
    response = client.post("/v1/users")
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    value = response.json()
    return UUID(value["user_id"]), {"Authorization": "Bearer " + value["api_key"]}


def test_acceptance(client, database, monkeypatch, caplog):
    a, auth = provision(client)
    b, other = provision(client)
    assert a != b and auth != other
    with Session(database) as s:
        digest = s.get(User, a).api_key_hash
        raw = auth["Authorization"].split()[1]
        assert digest == sha256(raw.encode()).hexdigest()
        assert raw not in repr(ProvisionedUser(user_id=a, api_key=SecretStr(raw)))
    denied = client.post("/v1/chat", headers=auth, json={"message": "Find Java jobs"})
    assert (
        denied.status_code == 503
        and denied.json()["detail"]["code"] == "provider_data_not_authorized"
    )
    search = calls(call("s", "search_jobs", {"query": "Java", "limit": 2}))
    patch = calls(
        call(
            "p",
            "update_preferences",
            {"dealbreakers": [{"field": "work_type", "value": "Contract"}]},
        )
    )
    model = FakeLLM(
        [
            search,
            searched,
            patch,
            search,
            searched,
            calls(call("d", "get_job_details", {"job_id": 2})),
            final("details"),
            search,
            searched,
        ]
    )
    monkeypatch.setitem(app.dependency_overrides, get_chat_model, lambda: model)
    limiter = RateLimiter(RateSettings(chat=3))
    monkeypatch.setitem(app.dependency_overrides, get_limiter, lambda: limiter)

    def chat(h, msg, conv=None, write=False):
        headers = {**h, "X-Allow-Preference-Updates": "true"} if write else h
        return client.post(
            "/v1/chat", headers=headers, json={"message": msg, "conversation_id": conv}
        )

    for h in (
        {},
        {"Authorization": "Basic ignored"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer invalid"},
        {"X-User-ID": str(a)},
    ):
        r = chat(h, "Find Java jobs")
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert not model.requests
    first = chat(auth, "Find Java jobs").json()
    conv = first["conversation_id"]
    assert {r["id"] for r in first["matches"]} == {1, 2} and first["preferences_version"] == 0
    second = chat(
        auth, "Update my preferences to exclude Contract jobs and search again", conv
    ).json()
    assert second["conversation_id"] == conv and second["preferences_version"] == 1
    assert [(r["id"], r["work_type"]) for r in second["matches"]] == [(2, "Full-time")]
    assert second["matches"][0]["evidence"][0]["quote"] == "Java Engineer"
    third = chat(auth, "Show details for job 2", conv).json()
    assert "Java Engineer" in third["reply"] and not third["matches"]
    before = len(model.requests)
    limited = chat(auth, "Find Java jobs", conv)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    foreign = chat(other, "continue", conv)
    unknown = chat(other, "continue", str(uuid4()))
    assert foreign.status_code == unknown.status_code == 404 and foreign.json() == unknown.json()
    assert len(model.requests) == before
    independent = chat(other, "Find Java jobs").json()
    assert independent["conversation_id"] != conv and {r["id"] for r in independent["matches"]} == {
        1,
        2,
    }
    assert client.get("/v1/preferences", headers=other).json()["version"] == 0
    assert client.get("/v1/preferences", headers=auth).json()["version"] == 1
    response = client.post(
        "/v1/search", headers=auth, json={"query": "Java", "use_preferences": True}
    )
    assert [r["id"] for r in response.json()["results"]] == [2]
    assert "update_preferences" not in model.requests[0].tools
    assert "update_preferences" in model.requests[2].tools
    assert len(model.requests) == 9
    assert all(
        r["evidence"]
        and all(
            q["quote"]
            in ("Java Engineer" if q["source"] == "title" else "Build Java backend services.")
            for q in r["evidence"]
        )
        for turn in (first, second, independent)
        for r in turn["matches"]
    )
    with Session(database) as s:
        assert s.get(Conversation, UUID(conv)).user_id == a
        messages = s.scalars(select(Message).where(Message.conversation_id == UUID(conv))).all()
        assert len(messages) == 14
        traces = s.scalars(
            select(ToolCall)
            .join(Message)
            .where(Message.conversation_id == UUID(conv))
            .order_by(ToolCall.id)
        ).all()
        assert [t.name for t in traces] == [
            "search_jobs",
            "update_preferences",
            "search_jobs",
            "get_job_details",
        ]
        assert all(t.error is None for t in traces)
        assert (
            s.scalar(
                select(func.count())
                .select_from(PreferenceVersion)
                .where(PreferenceVersion.user_id == b)
            )
            == 0
        )
    assert raw not in caplog.text
    assert (
        client.put("/v1/preferences", headers=other, json={"roles": ["Developer"]}).json()[
            "version"
        ]
        == 1
    )
    assert client.put("/v1/preferences", headers=other, json={"roles": [raw]}).status_code == 422
    assert raw not in client.get("/v1/preferences", headers=other).text


def test_validation_and_safe_failures(client, database, monkeypatch):
    uid, h = provision(client)
    key = h["Authorization"].split()[1]
    model = FakeLLM([])
    monkeypatch.setitem(app.dependency_overrides, get_chat_model, lambda: model)
    for body in [
        {"message": " "},
        {"message": 123},
        {"message": "x" * 3001},
        {"message": "ok", "conversation_id": "broken"},
        {"message": "ok", "user_id": str(uid)},
        {"message": key},
    ]:
        response = client.post("/v1/chat", headers=h, json=body)
        assert response.status_code == 422 and key not in response.text
    for target in ("/v1/chat?user_id=" + str(uid), "/v1/chat"):
        response = client.post(target, headers={**h, "X-User-ID": str(uid)}, json={"message": "ok"})
        assert response.status_code == 422
    assert not model.requests
    duplicate = [("Authorization", h["Authorization"])] * 2
    for headers in (duplicate, {"Authorization": "Bearer  " + key}):
        denied = client.get("/v1/preferences", headers=headers)
        assert denied.status_code == 401 and key not in denied.text
    altered = key[:-1] + ("A" if key[-1] != "A" else "B")
    response = client.get("/v1/preferences", headers={"Authorization": "Bearer " + altered})
    assert response.status_code == 401 and altered not in response.text
    for path in ("/v1/search", "/v1/chat"):
        assert (
            client.post(
                path, headers={"Authorization": "invalid"}, json={"message": "ok", "query": "x"}
            ).status_code
            == 401
        )
    for script, expected in [
        ([AgentError("timeout")] * 2, 504),
        ([ModelTurn(stop="stop", text="{}")] * 2, 502),
        ([AgentError("authentication")], 503),
    ]:
        monkeypatch.setitem(app.dependency_overrides, get_chat_model, lambda: FakeLLM(script))
        response = client.post("/v1/chat", headers=h, json={"message": "Find roles"})
        assert response.status_code == expected and key not in response.text

    class BrokenSession(Session):
        def scalar(self, *args, **kwargs):
            raise SQLAlchemyError("internal database detail")

    def broken():
        with BrokenSession(database) as s:
            yield s

    monkeypatch.setitem(app.dependency_overrides, get_session, broken)
    response = client.get("/v1/preferences", headers=h)
    assert response.status_code == 503 and "internal database detail" not in response.text


def test_anonymous_and_authenticated_limits(client, monkeypatch):
    now = [0.0]
    limits = RateLimiter(
        RateSettings(provision=1, anonymous=1, authenticated=1), clock=lambda: now[0]
    )
    monkeypatch.setitem(app.dependency_overrides, get_limiter, lambda: limits)
    _, h = provision(client)
    spoof = {"X-Forwarded-For": "192.0.2.8"}
    assert client.post("/v1/users", headers=spoof).headers["retry-after"] == "3600"
    assert (
        client.post("/v1/search", json={"query": "Java", "use_preferences": False}).status_code
        == 200
    )
    assert client.post("/v1/search", headers=spoof, json={"query": "Java"}).status_code == 429
    assert client.get("/v1/preferences", headers=h).status_code == 200
    assert client.put("/v1/preferences", headers=h, json={}).status_code == 429
    now[0] = 3600
    assert client.post("/v1/users").status_code == 201


def test_concurrent_continuation(client, database, monkeypatch):
    _, h = provision(client)
    entered, release = Event(), Event()

    def wait(request):
        entered.set()
        assert release.wait(10)
        return final("help")

    model = FakeLLM([final("help"), wait])
    monkeypatch.setitem(app.dependency_overrides, get_chat_model, lambda: model)

    def post(conv=None):
        return client.post("/v1/chat", headers=h, json={"message": "help", "conversation_id": conv})

    conv = post().json()["conversation_id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        work = pool.submit(post, conv)
        try:
            assert entered.wait(10)
            assert database.pool.checkedout() == 0
            assert post(conv).status_code == 409 and len(model.requests) == 2
        finally:
            release.set()
        assert work.result().status_code == 200


def test_correlated_provider_interruption_and_recovery(client, database, monkeypatch, capfd):
    import json

    uid, auth = provision(client)
    correlation = str(uuid4())
    marker = "synthetic-private-project"
    model = FakeLLM(
        [
            AgentError("timeout"),
            final("help"),
            calls(call("write", "update_preferences", {"locations": [marker]})),
            AgentError("network"),
            AgentError("network"),
            calls(call("read", "search_jobs", {"query": "Java"})),
            searched,
            ModelTurn(stop="stop", text="{}"),
            ModelTurn(stop="stop", text="{}"),
            final("help"),
        ]
    )
    monkeypatch.setitem(app.dependency_overrides, get_chat_model, lambda: model)

    def post(conv=None, write=False):
        return client.post(
            "/v1/chat",
            headers={
                **auth,
                "X-Request-ID": correlation,
                "X-Allow-Preference-Updates": str(write).lower(),
            },
            json={"message": marker, "conversation_id": conv},
        )

    first = post()
    assert first.status_code == 200 and len(model.requests) == 2
    conv = first.json()["conversation_id"]
    failed = post(conv, True)
    assert failed.status_code == 503 and len(model.requests) == 5
    assert failed.headers["X-Request-ID"] == correlation
    with Session(database) as session:
        versions = session.scalars(
            select(PreferenceVersion).where(PreferenceVersion.user_id == uid)
        ).all()
        assert len(versions) == 1 and versions[0].prefs["locations"] == [marker]
    assert post(conv).status_code == 200
    exhausted = post(conv)
    assert (
        exhausted.status_code == 502
        and exhausted.json()["detail"]["code"] == "invalid_agent_response"
    )
    assert post(conv).status_code == 200 and len(model.requests) == 10
    output = capfd.readouterr().err
    assert marker not in output + failed.text + exhausted.text
    assert auth["Authorization"].split()[1] not in output
    rows = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    correlated = [r for r in rows if r.get("request_id") == correlation]
    for event in ("http.request", "agent.run", "agent.tool", "retrieval.search", "embedding.query"):
        assert any(r["event"] == event for r in correlated), event
    tools = [r for r in correlated if r["event"] == "agent.tool"]
    assert [(r["tool"], r["outcome"]) for r in tools] == [
        ("update_preferences", "success"),
        ("search_jobs", "success"),
    ]
    assert all(r["duration_ms"] >= 0 for r in correlated)
    assert [r["outcome"] for r in correlated if r["event"] == "agent.run"] == [
        "success",
        "failure",
        "success",
        "failure",
        "success",
    ]


def test_rollback_and_recovery_after_flush(client, database, monkeypatch, capfd):
    from sqlalchemy import event

    marker = "private-persistence-error"
    with Session(database) as s:
        initial = s.scalar(select(func.count()).select_from(User))

    def broken_sessions():
        with Session(database) as s:

            def fail(*args):
                raise SQLAlchemyError(marker)

            event.listen(s, "after_flush_postexec", fail)
            yield s

    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, get_session, broken_sessions)
        response = client.post("/v1/users")
        assert (
            response.status_code == 503
            and response.json()["detail"]["code"] == "provisioning_unavailable"
        )
        assert UUID(response.headers["X-Request-ID"]).version == 4
    with Session(database) as s:
        assert s.scalar(select(func.count()).select_from(User)) == initial
    assert client.post("/v1/users").status_code == 201
    assert marker not in response.text + capfd.readouterr().err


def test_database_connect_failure_blocks_inference_then_recovers(
    client, database, monkeypatch, capfd
):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import OperationalError

    marker = "private-connection-marker"
    _, headers = provision(client)
    model = FakeLLM([final("help")])
    monkeypatch.setitem(app.dependency_overrides, get_chat_model, lambda: model)

    def unavailable():
        raise OperationalError("private statement", {}, OSError(marker))

    broken = create_engine(database.url, creator=unavailable)

    def session():
        with Session(broken) as db:
            yield db

    try:
        with monkeypatch.context() as patch:
            patch.setitem(app.dependency_overrides, get_session, session)
            response = client.post("/v1/chat", headers=headers, json={"message": "help"})
            assert response.status_code == 503
            assert response.json()["detail"]["code"] == "authentication_unavailable"
            assert not model.requests
    finally:
        broken.dispose()
    response_ok = client.post("/v1/chat", headers=headers, json={"message": "help"})
    assert response_ok.status_code == 200 and len(model.requests) == 1
    assert marker not in response.text + capfd.readouterr().err
