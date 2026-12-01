"""Sequential local functions and strict final drafts over GroqCloud HTTPS."""

import json
import math
import os
import re
from http.client import HTTPException, HTTPSConnection
from time import monotonic, sleep

from app.agent.llm_client import AgentError, ModelRequest, ModelTurn, RateLimited, ToolRequest
from app.agent.worker import Worker
from app.schemas.preferences import PreferencePatch

MODEL = "openai/gpt-oss-120b"
MAX_REQUESTS = 40
MAX_TOKENS = 100_000
FUNCTION_HELP = {
    "search_jobs": 'Find eligible postings. Example: {"query":"backend engineer","limit":2}.',
    "get_job_details": 'Read one posting by its numeric ID. Example arguments: {"job_id":5}.',
    "update_preferences": 'Save only requested changes. Example arguments: {"roles":["Analyst"]}.',
}
LIMIT_HEADERS = tuple(
    f"x-ratelimit-{field}-{unit}"
    for field in ("remaining", "reset", "limit")
    for unit in ("requests", "tokens")
)
DURATION = re.compile(
    r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?(?:(\d+)ms)?"
)
CONTACT = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<![\w.])(?:\+?\d{1,3}[ -]?)?"
    r"(?:\(\d{3}\)[ -]?|\d{3}[- .])\d{3}[- .]\d{4}\b|(?<![\w.])\+?\d{10,15}(?![\w.])"
    r"|(?:phone|mobile|tel(?:ephone)?|whatsapp|fax)\s*[:+(\d][\d\s().+-]{6,}",
    re.I,
)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def wire_schema(schema, *, strict=False):
    definitions = schema.get("$defs", {})

    def visit(node):
        if isinstance(node, list):
            return [visit(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return visit(definitions[node["$ref"].removeprefix("#/$defs/")])
        skip = {"title", "description", "default", "$defs"}
        if strict:
            # The local Draft still enforces size and numeric constraints.
            skip.update(("exclusiveMinimum", "maxItems", "minLength", "maxLength"))
        result = {k: visit(v) for k, v in node.items() if k not in skip and k != "properties"}
        if "properties" in node:
            result["properties"] = {
                name: visit(field) for name, field in node["properties"].items()
            }
        return result

    return visit(schema)


def body_for(request: ModelRequest):
    messages = []
    for m in request.messages:
        if "calls" in m:
            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": c["id"],
                            "function": {"name": c["name"], "arguments": compact(c["arguments"])},
                        }
                        for c in m["calls"]
                    ],
                }
            )
        elif m["role"] == "tool":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": m["call_id"],
                    "content": compact(json.loads(m["content"])),
                }
            )
        else:
            messages.append(dict(m))
    body = {
        "model": MODEL,
        "messages": messages,
        "reasoning_effort": "low",
        "temperature": 0.1,
        "include_reasoning": False,
        "max_completion_tokens": request.max_output,
    }
    if request.tools:
        permission = "allowed" if "update_preferences" in request.tools else "disabled"
        instruction = (
            f" Preference updates are {permission} this round. Call one function at a time."
            " When the requested operations have returned, answer with the plain text READY."
            " A separate step writes the final answer."
        )
        if messages and messages[0]["role"] == "system":
            messages[0]["content"] += instruction
        else:
            messages.insert(0, {"role": "system", "content": instruction.strip()})
        schemas = dict(request.tools)
        schemas.setdefault("update_preferences", PreferencePatch.model_json_schema())
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": k,
                    "description": FUNCTION_HELP[k],
                    "parameters": wire_schema(v),
                },
            }
            for k, v in schemas.items()
        ]
        body["tool_choice"] = "auto"
    else:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "career_reply",
                "strict": True,
                "schema": wire_schema(request.final_schema, strict=True),
            },
        }
    return body


def normalize(raw, ordinary):
    try:
        if raw["model"] != MODEL:
            raise AgentError("unexpected_provider_model")
        (choice,) = raw["choices"]
        msg = choice["message"]
        reason = choice["finish_reason"]
        if (
            msg.get("role") != "assistant"
            or msg.get("refusal")
            or reason not in ("stop", "tool_calls")
        ):
            raise AgentError("unsupported_completion")
        items = msg.get("tool_calls") or []
        if (
            not isinstance(items, list)
            or bool(items) != (reason == "tool_calls")
            or len(items) > 1
            or (items and not ordinary)
        ):
            raise AgentError("invalid_provider_response")
        calls = []
        for c in items:
            if c["type"] != "function":
                raise AgentError("unsupported_completion")
            calls.append(ToolRequest(id=c["id"], **c["function"]))
        usage = raw.get("usage")
        counts = {}
        if isinstance(usage, dict):
            counts = {
                k: usage[k]
                for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                if k in usage
            }
            details = usage.get("completion_tokens_details") or {}
            if "reasoning_tokens" in details:
                counts["reasoning_tokens"] = details["reasoning_tokens"]
            if any(type(v) is not int or v < 0 for v in counts.values()):
                raise AgentError("invalid_provider_response")
        return ModelTurn(
            text="" if ordinary else msg.get("content") or "",
            calls=calls,
            stop="tools" if calls else "finalize" if ordinary else "stop",
            usage=counts or None,
        )
    except (TypeError, KeyError, ValueError, AttributeError):
        raise AgentError("invalid_provider_response") from None


def seconds(value):
    if not value:
        return None
    try:
        result = float(value)
    except ValueError:
        match = DURATION.fullmatch(value)
        if not match:
            return None
        h, m, s, ms = (float(v or 0) for v in match.groups())
        result = h * 3600 + m * 60 + s + ms / 1000
    return result if result >= 0 and math.isfinite(result) else None


class Transport:
    def send(self, payload, timeout, ordinary):
        key = os.getenv("GROQ_API_KEY")
        if not key:
            raise AgentError("missing_provider_key")
        connection = HTTPSConnection("api.groq.com", timeout=timeout)
        try:
            connection.request(
                "POST",
                "/openai/v1/chat/completions",
                payload,
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            # Only numeric quota values cross the process boundary.
            headers = {}
            for name in ("retry-after", *LIMIT_HEADERS):
                value = response.getheader(name)
                if value and len(value) < 48:
                    if "reset" in name or name == "retry-after":
                        number = seconds(value)
                    else:
                        number = int(value) if value.isascii() and value.isdecimal() else None
                    if number is not None:
                        headers[name] = number
            raw = response.read(96001)
            if len(raw) > 96000:
                raise AgentError("invalid_provider_response")
            if response.status == 200:
                return response.status, headers, normalize(json.loads(raw), ordinary)
            code = None
            if response.status == 400:
                try:
                    error = json.loads(raw)["error"]
                    code = error["code"]
                    if code == "tool_use_failed":
                        # Surface only known categories, never the model's failed generation.
                        hint = str(error.get("message", "")).lower()
                        if "not in request.tools" in hint:
                            return response.status, headers, "tool_generation_unlisted_function"
                        if "schema" in hint or "arguments" in hint:
                            return response.status, headers, "tool_generation_invalid_arguments"
                except (ValueError, KeyError, TypeError):
                    pass
            if code == "json_validate_failed" and not ordinary:
                return response.status, headers, "invalid_draft_schema"
            if code == "tool_use_failed":
                return response.status, headers, "tool_generation_failed"
            return response.status, headers, "provider_rejected"
        except TimeoutError:
            raise AgentError("timeout") from None
        except (OSError, HTTPException):
            raise AgentError("network") from None
        except (UnicodeError, ValueError, RecursionError):
            raise AgentError("invalid_provider_response") from None
        finally:
            connection.close()


class GroqClient:
    """One sequential acceptance run shares these reservations across every turn."""

    def __init__(self, *, rpm=30, tpm=8000):
        self.rpm = rpm
        self.tpm = tpm
        self.request_limit = MAX_REQUESTS
        self.token_limit = MAX_TOKENS
        self.tokens = 0
        self.attempts = 0
        self.usage = []
        self.rate_events = []
        self.headers = {}
        self.request_times = []
        self.headers_at = 0.0

    def complete(self, request):
        if not os.getenv("GROQ_API_KEY"):
            raise AgentError("missing_provider_key")
        until = request.deadline or monotonic() + request.timeout
        body = body_for(request)
        # Screen the full outgoing history, including all tool results, before any network I/O.
        from app.agent.tools import safe_text

        messages = compact(body["messages"])
        safe_text(messages)
        if CONTACT.search(messages):
            raise AgentError("contact_in_context")
        payload = compact(body).encode()
        if len(payload) > 32_768:
            raise AgentError("request_too_large")
        reserve = len(payload) + 256 + request.max_output
        if self.attempts >= self.request_limit:
            raise AgentError("request_budget_exhausted")
        if self.tokens + reserve > self.token_limit:
            raise AgentError("token_budget_exhausted")
        if reserve > self.tpm:
            raise AgentError("request_exceeds_token_rate")
        now = monotonic()
        self.request_times = [t for t in self.request_times if t > now - 60]
        wait = 0
        if len(self.request_times) >= self.rpm:
            wait = 60 - (now - self.request_times[0])
        if self.headers.get("x-ratelimit-remaining-requests", 1) == 0:
            raise AgentError("daily_quota_exhausted")
        if self.headers.get("x-ratelimit-remaining-tokens", reserve) < reserve:
            wait = max(
                wait, self.headers_at + self.headers.get("x-ratelimit-reset-tokens", 60) - now
            )
        if wait > 0:
            if now + wait >= until:
                raise AgentError("rate_window_exceeds_deadline")
            sleep(wait)
        timeout = min(request.timeout, until - monotonic())
        if timeout <= 0:
            raise AgentError("deadline")
        deadline = monotonic() + timeout

        self.tokens += reserve
        self.attempts += 1
        self.request_times.append(monotonic())
        worker = Worker(Transport)
        try:
            status, self.headers, result = worker.call(
                "send", (payload, timeout, bool(request.tools)), deadline, "timeout"
            )
        finally:
            worker.close()
        self.headers_at = monotonic()
        if "x-ratelimit-limit-tokens" in self.headers:
            self.tpm = min(self.tpm, self.headers["x-ratelimit-limit-tokens"])
        if status == 429:
            delays = [self.headers.get("retry-after", 0)]
            for unit in ("tokens", "requests"):
                if self.headers.get(f"x-ratelimit-remaining-{unit}") == 0:
                    delays.append(self.headers.get(f"x-ratelimit-reset-{unit}", 60))
            delay = max(delays) or 60
            self.rate_events.append(
                {"attempt": self.attempts, "wait_seconds": delay, "headers": self.headers.copy()}
            )
            if self.headers.get("x-ratelimit-remaining-requests") == 0:
                raise AgentError("daily_quota_exhausted")
            raise RateLimited(delay)
        if status in (401, 403):
            raise AgentError("authentication")
        if status == 404:
            raise AgentError("model_unavailable")
        if status == 408:
            raise AgentError("timeout")
        if 500 <= status < 600:
            raise AgentError("provider_unavailable")
        if status != 200:
            raise AgentError(result)
        self.usage.append(result.usage)
        if result.usage:
            actual = result.usage.get("total_tokens")
            if actual is None and {"prompt_tokens", "completion_tokens"} <= result.usage.keys():
                actual = result.usage["prompt_tokens"] + result.usage["completion_tokens"]
            if actual is not None:
                self.tokens += actual - reserve
        return result
