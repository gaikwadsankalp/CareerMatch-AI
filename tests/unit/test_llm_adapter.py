import json
from uuid import uuid4

import pytest

from app.agent import groq_client as groq
from app.agent.llm_client import AgentError, FakeLLM, ModelRequest, ModelTurn, RateLimited
from app.agent.tools import REGISTRY
from app.schemas.chat import Draft


def request(tools=True):
    return ModelRequest(
        [{"role": "user", "content": "jobs"}],
        {k: v.model_json_schema() for k, v in REGISTRY.items()} if tools else {},
        Draft.model_json_schema(),
        2,
        300,
    )


def raw(reason="stop", **message):
    return {
        "model": groq.MODEL,
        "choices": [{"finish_reason": reason, "message": {"role": "assistant", **message}}],
    }


def test_wire_contract():
    req = request()
    req.messages.extend(
        [
            {
                "role": "assistant",
                "calls": [{"id": "abc", "name": "search_jobs", "arguments": {"query": "Java"}}],
            },
            {"role": "tool", "call_id": "abc", "content": "{}"},
        ]
    )
    body = groq.body_for(req)
    assert body["temperature"] == 0.1
    assert all(t["function"]["description"] for t in body["tools"])
    funcs = {t["function"]["name"]: t["function"]["parameters"] for t in body["tools"]}
    assert set(funcs) == set(REGISTRY)
    patch = funcs["update_preferences"]
    assert not patch.get("required") and patch["additionalProperties"] is False
    assert any(t.get("type") == "null" for t in patch["properties"]["remote"]["anyOf"])
    assert "response_format" not in body and "parallel_tool_calls" not in body
    assert body["reasoning_effort"] == "low" and body["include_reasoning"] is False
    assert body["max_completion_tokens"] == 300 and body["model"] == "openai/gpt-oss-120b"
    result = body["messages"][-1]
    call = body["messages"][-2]["tool_calls"][0]
    assert result["tool_call_id"] == call["id"] == "abc"
    assert json.loads(call["function"]["arguments"]) == {"query": "Java"}
    final = groq.body_for(request(False))
    assert "tools" not in final and "tool_choice" not in final
    schema = final["response_format"]["json_schema"]
    assert schema["strict"] and schema["schema"]["required"] == ["reply", "matches"]
    scripted = FakeLLM([ModelTurn(text="{}", stop="stop"), AgentError("timeout")])
    assert scripted.complete(req).text == "{}"
    with pytest.raises(AgentError, match="timeout"):
        scripted.complete(req)
    assert len(scripted.requests) == 2


def test_normalize():
    call = {
        "type": "function",
        "id": "original",
        "function": {"name": "search_jobs", "arguments": '{"query":"java"}'},
    }
    turn = groq.normalize(raw("tool_calls", tool_calls=[call]), True)
    assert turn.calls[0].id == "original" and turn.usage is None
    reply = raw(content='{"reply":"help","matches":[]}', reasoning="hidden")
    reply["usage"] = {
        "prompt_tokens": 11,
        "completion_tokens": 8,
        "total_tokens": 19,
        "completion_tokens_details": {"reasoning_tokens": 5},
    }
    assert groq.normalize(reply, True).stop == "finalize"
    final = groq.normalize(reply, False)
    assert final.stop == "stop" and final.usage["reasoning_tokens"] == 5
    assert "hidden" not in final.model_dump_json()
    for malformed in [
        raw("tool_calls", tool_calls=[call, call]),
        raw("tool_calls", tool_calls=[{}]),
        raw("tool_calls"),
        {"choices": []},
    ]:
        with pytest.raises(AgentError):
            groq.normalize(malformed, True)
    with pytest.raises(AgentError):
        groq.normalize(raw("tool_calls", tool_calls=[call]), False)


class MockConnection:
    status = 200
    headers = {}
    data = b"{}"

    def __init__(self, host, timeout):
        assert host == "api.groq.com" and timeout > 0

    def request(self, method, path, body, headers):
        import os

        assert (method, path) == ("POST", "/openai/v1/chat/completions")
        assert headers["Authorization"] == "Bearer " + os.environ["GROQ_API_KEY"]
        assert json.loads(body)["model"] == groq.MODEL

    def getresponse(self):
        return self

    def getheader(self, name, default=None):
        return self.headers.get(name.lower(), default)

    def read(self, limit):
        return self.data[:limit]

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", uuid4().hex)
    monkeypatch.setattr(groq, "HTTPSConnection", MockConnection)

    class LocalWorker:
        def __init__(self, factory):
            self.instance = factory()

        def call(self, method, args, *rest):
            return getattr(self.instance, method)(*args)

        def close(self):
            pass

    monkeypatch.setattr(groq, "Worker", LocalWorker)
    return groq.GroqClient()


def test_transport_and_reservations(client, monkeypatch):
    monkeypatch.setattr(MockConnection, "data", json.dumps(raw(content="ready")).encode())
    assert client.complete(request()).stop == "finalize"
    assert client.attempts == 1 and client.tokens > 300 and client.usage == [None]
    client.request_limit = 1
    with pytest.raises(AgentError, match="request_budget"):
        client.complete(request())
    client.request_limit = 40
    client.token_limit = client.tokens
    with pytest.raises(AgentError, match="token_budget"):
        client.complete(request())
    assert client.attempts == 1


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "authentication"),
        (403, "authentication"),
        (503, "provider_unavailable"),
        (400, "tool_generation_failed"),
        (404, "model_unavailable"),
    ],
)
def test_http_failures(client, monkeypatch, status, code):
    monkeypatch.setattr(MockConnection, "status", status)
    monkeypatch.setattr(
        MockConnection, "data", b'{"error":{"code":"tool_use_failed","message":"private"}}'
    )
    with pytest.raises(AgentError) as exc:
        client.complete(request())
    assert str(exc.value) == code and client.attempts == 1


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(MockConnection, "status", 429)
    monkeypatch.setattr(
        MockConnection,
        "headers",
        {
            "retry-after": "4",
            "x-ratelimit-remaining-tokens": "0",
            "x-ratelimit-reset-tokens": "5.5s",
        },
    )
    with pytest.raises(RateLimited) as exc:
        client.complete(request())
    assert exc.value.delay == 5.5 and len(client.rate_events) == 1


def test_timeout_and_credentials(client, monkeypatch):
    def timeout(self):
        raise TimeoutError

    monkeypatch.setattr(MockConnection, "getresponse", timeout)
    with pytest.raises(AgentError, match="timeout"):
        client.complete(request())
    monkeypatch.delenv("GROQ_API_KEY")
    with pytest.raises(AgentError, match="missing_provider_key"):
        client.complete(request())
    assert client.attempts == 1


@pytest.mark.parametrize("content", ["Contact someone@example.test", "Telephone +1 (555) 123-4567"])
def test_contact_check_before_send(client, content):
    req = request()
    req.messages[0]["content"] = content
    with pytest.raises(AgentError, match="contact"):
        client.complete(req)
    assert client.attempts == 0


def test_reported_usage_and_quota(client, monkeypatch):
    reply = raw(content='{"reply":"help","matches":[]}')
    reply["usage"] = {
        "prompt_tokens": 120,
        "completion_tokens": 50,
        "completion_tokens_details": {"reasoning_tokens": 30},
    }
    monkeypatch.setattr(MockConnection, "data", json.dumps(reply).encode())
    monkeypatch.setattr(MockConnection, "headers", {"x-ratelimit-remaining-requests": "0"})
    assert client.complete(request(False)).usage["reasoning_tokens"] == 30
    assert client.tokens == 170
    with pytest.raises(AgentError, match="daily_quota_exhausted"):
        client.complete(request())
    assert client.attempts == 1


def test_strict_provider_validation_error(client, monkeypatch):
    monkeypatch.setattr(MockConnection, "status", 400)
    monkeypatch.setattr(MockConnection, "data", b'{"error":{"code":"json_validate_failed"}}')
    with pytest.raises(AgentError, match="invalid_draft_schema"):
        client.complete(request(False))


def test_live_runner_gates(monkeypatch):
    from scripts import verify_agent

    monkeypatch.setenv("GROQ_API_KEY", uuid4().hex)
    monkeypatch.setattr("sys.argv", ["verify_agent", "--run-five"])
    with pytest.raises(SystemExit, match="Confirm Free"):
        verify_agent.main()
    monkeypatch.setattr(
        "sys.argv",
        [
            "verify_agent",
            "--run-five",
            "--confirmed-free",
            "--remaining-daily-requests",
            "2",
        ],
    )
    with pytest.raises(SystemExit, match="quota"):
        verify_agent.main()


def test_reviewed_restart_preserves_budget(tmp_path):
    from scripts.verify_agent import next_ledger

    client = groq.GroqClient()
    path, case = next_ledger(tmp_path, client, False)
    assert case == 1
    rows = [
        {"model": groq.MODEL, "request_cap": 40, "token_cap": 100000},
        {
            "case": 1,
            "turn": 1,
            "failure": "tool_generation_failed",
            "provider_attempts": 2,
            "cumulative_tokens_used_or_reserved": 7440,
        },
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(SystemExit):
        next_ledger(tmp_path, client, False)
    second, case = next_ledger(tmp_path, client, True)
    assert case == 1 and second != path and client.attempts == 2 and client.tokens == 7440
    second.write_text("{}\n")
    with pytest.raises(SystemExit):
        next_ledger(tmp_path, client, True)


def test_malformed_response_and_recovery(client, monkeypatch):
    monkeypatch.setattr(MockConnection, "data", b'{"private-provider-marker":')
    with pytest.raises(AgentError) as error:
        client.complete(request())
    assert str(error.value) == "invalid_provider_response" and client.attempts == 1
    monkeypatch.setattr(MockConnection, "data", json.dumps(raw(content="ready")).encode())
    assert client.complete(request()).stop == "finalize" and client.attempts == 2
