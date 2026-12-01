import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import app
from app.observability import RequestLogging, request_id


def records(capfd):
    return [
        json.loads(line) for line in capfd.readouterr().err.splitlines() if line.startswith("{")
    ]


def test_generated_and_invalid_request_ids(capfd):
    secret = "private-content-marker"
    with TestClient(app) as client:
        for headers in (
            [],
            [("X-Request-ID", secret)],
            [("X-Request-ID", "a" * 2048)],
            [("X-Request-ID", str(uuid4()))] * 2,
        ):
            response = client.get("/" + secret + "?prompt=" + secret, headers=headers)
            assert response.status_code == 404
            value = response.headers["X-Request-ID"]
            assert UUID(value).version == 4
            rows = records(capfd)
            assert len(rows) == 1
            row = rows[0]
            assert row["request_id"] == value and row["route"] == "unmatched"
            assert row["status"] == 404 and row["method"] == "GET"
            assert row["timestamp"] and row["duration_ms"] >= 0 and row["severity"] == "WARNING"
            assert secret not in json.dumps(rows) + response.text


def test_concurrent_request_context_and_unexpected_error(capfd):
    api = FastAPI()
    api.add_middleware(RequestLogging)
    barrier = Barrier(2)
    marker = "private-exception-marker"

    @api.get("/records/{name}")
    def endpoint(name: str):
        barrier.wait(timeout=8)
        if name == marker:
            raise RuntimeError(marker)
        return {"correlation": request_id.get()}

    ids = [str(uuid4()), str(uuid4())]
    with TestClient(api) as client, ThreadPoolExecutor(2) as pool:

        def get(i):
            return client.get(
                "/records/" + ("valid" if i == 0 else marker),
                headers={"X-Request-ID": ids[i], "Authorization": "Bearer " + marker},
            )

        ok, failed = pool.map(get, (0, 1))
    assert ok.json() == {"correlation": ids[0]}
    assert failed.status_code == 500 and failed.json() == {"detail": {"code": "internal_error"}}
    assert [r.headers["X-Request-ID"] for r in (ok, failed)] == ids
    rows = records(capfd)
    assert {r["request_id"]: r["status"] for r in rows} == dict(zip(ids, (200, 500), strict=True))
    assert all(r["route"] == "/records/{name}" for r in rows)
    assert next(r for r in rows if r["status"] == 500)["error_category"] == "unexpected"
    assert marker not in json.dumps(rows) + failed.text
    assert request_id.get() is None
