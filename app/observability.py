"""Content-free JSON events for HTTP requests, agent operations and retrieval."""

import json
import logging
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from app.agent.llm_client import AgentError
from app.services.embeddings import EmbeddingUnavailable

request_id = ContextVar("request_id", default=None)
_UUID4 = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_logger = logging.getLogger("careermatch.events")
_logger.setLevel(logging.INFO)
_logger.propagate = False
if not _logger.handlers:
    _logger.addHandler(logging.StreamHandler(sys.__stderr__))


def record(event, level=logging.INFO, **fields):
    # Callers supply only static names, counters, durations and allowlisted categories.
    payload = {
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "severity": logging.getLevelName(level),
        "event": event,
        "request_id": request_id.get(),
        **fields,
    }
    _logger.log(level, json.dumps(payload, separators=(",", ":")))


def agent_category(code):
    if code in {"timeout", "deadline", "tool_timeout"}:
        return "timeout"
    if code in {"network", "provider_unavailable", "authentication", "rate_limited"}:
        return "provider"
    if code in {"invalid_final", "invalid_provider_response", "unsupported_completion"}:
        return "invalid_response"
    if code in {"database_failure", "read_connection_lost"}:
        return "database"
    if code == "embedding_unavailable":
        return "embedding"
    if code == "operation_failed":
        return "unexpected"
    return "agent_failure"


@contextmanager
def observed(event):
    start = perf_counter()
    category = None
    try:
        yield
    except Exception as exc:
        if isinstance(exc, AgentError):
            category = agent_category(str(exc))
        elif isinstance(exc, SQLAlchemyError):
            category = "database"
        else:
            category = "embedding" if isinstance(exc, EmbeddingUnavailable) else "unexpected"
        raise
    finally:
        record(
            event,
            logging.ERROR if category else logging.INFO,
            duration_ms=round((perf_counter() - start) * 1000, 3),
            outcome="failure" if category else "success",
            error_category=category,
        )


class RequestLogging:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        values = [v for k, v in scope["headers"] if k.lower() == b"x-request-id"]
        value = (
            values[0].decode("ascii")
            if len(values) == 1 and _UUID4.fullmatch(values[0])
            else str(uuid4())
        )
        token = request_id.set(value)
        start = perf_counter()
        status = None
        category = None

        async def respond(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = value
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except Exception as exc:
            database = isinstance(exc, SQLAlchemyError)
            category = "database" if database else "unexpected"
            if status is not None:
                # Headers already left the server. Abort streaming with a content-free exception.
                raise RuntimeError("response_interrupted") from None
            code = "database_unavailable" if database else "internal_error"
            response = JSONResponse(
                {"detail": {"code": code}}, status_code=503 if database else 500
            )
            await response(scope, receive, respond)
        finally:
            try:
                route = getattr(scope.get("route"), "path", None) or "unmatched"
                method = scope["method"]
                if method not in {
                    "GET",
                    "POST",
                    "PUT",
                    "PATCH",
                    "DELETE",
                    "HEAD",
                    "OPTIONS",
                    "TRACE",
                    "CONNECT",
                }:
                    method = "OTHER"
                level = logging.INFO
                if status is None or status >= 500 or category:
                    level = logging.ERROR
                elif status >= 400:
                    level = logging.WARNING
                category = category or {
                    401: "authentication",
                    403: "forbidden",
                    404: "not_found",
                    405: "method",
                    409: "conflict",
                    422: "validation",
                    429: "rate_limit",
                    500: "unexpected",
                    502: "invalid_response",
                    503: "unavailable",
                    504: "timeout",
                }.get(status)
                record(
                    "http.request",
                    level,
                    method=method,
                    route=route,
                    status=status,
                    duration_ms=round((perf_counter() - start) * 1000, 3),
                    error_category=category,
                )
            finally:
                request_id.reset(token)
