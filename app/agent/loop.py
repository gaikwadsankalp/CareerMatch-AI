"""Internal synchronous entry point. Provider waits occur outside PostgreSQL transactions."""

import json
import logging
from dataclasses import dataclass, field
from time import monotonic, sleep
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.llm_client import AgentError, LLMClient, ModelRequest, RateLimited
from app.agent.prompts import FINAL, SYSTEM
from app.agent.tools import REGISTRY, ToolContext, arguments, safe_text
from app.agent.worker import Worker
from app.observability import agent_category, observed, record
from app.schemas.chat import ChatResult, Draft


class Limits(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid")
    rounds: int = Field(default=6, ge=1, le=6)
    tools: int = Field(default=10, ge=1, le=10)
    provider_seconds: float = Field(default=30, gt=0, le=30)
    tool_seconds: float = Field(default=25, gt=0, le=120)
    total_seconds: float = Field(default=120, gt=0, le=120)
    max_output: int = Field(default=900, ge=128, le=1500)


@dataclass
class Audit:
    rounds: int = 0
    retries: int = 0
    repairs: int = 0
    finalizations: int = 0
    validation_errors: list[str] = field(default_factory=list)
    calls: list = field(default_factory=list)
    usage: list = field(default_factory=list)


class Agent:
    def __init__(self, llm: LLMClient, context: ToolContext, limits: Limits | None = None):
        self.llm = llm
        self.context = context
        self.limits = limits or Limits()
        self.audit = Audit()

    @observed("agent.run")
    def run(
        self, user_id: UUID, text: str, conversation_id: UUID | None = None, *, allow_updates=False
    ) -> ChatResult:
        if not isinstance(text, str) or not text.strip() or len(text) > 3000:
            raise AgentError("invalid_message")
        safe_text(text)
        self.audit = Audit()
        until = monotonic() + self.limits.total_seconds
        worker = Worker(self.context)

        def db(method, *args):
            deadline = min(until, monotonic() + self.limits.tool_seconds)
            return worker.call(
                method, args, deadline, "deadline" if deadline == until else "tool_timeout"
            )

        started = False
        try:
            conv, history, snapshot = db("start", user_id, conversation_id, text)
            started = True
            context = json.dumps(snapshot, ensure_ascii=False)
            safe_text(context)
            messages = [
                {"role": "system", "content": SYSTEM},
                *history,
                {
                    "role": "user",
                    "content": "<saved_preferences_json>\n"
                    + context
                    + "\n</saved_preferences_json>",
                },
                {"role": "user", "content": text},
            ]
            tools = {
                name: schema.model_json_schema()
                for name, schema in REGISTRY.items()
                if allow_updates or name != "update_preferences"
            }
            seen = {}
            last_write = None
            for _ in range(self.limits.rounds):
                self.audit.rounds += 1
                turn = self._model(messages, tools, until)
                if turn.stop in ("stop", "finalize") and not turn.calls:
                    try:
                        if turn.stop == "finalize":
                            self.audit.finalizations += 1
                            turn = self._model(messages, {}, until, expected=db("expected_reply"))
                            if turn.stop != "stop" or turn.calls:
                                raise AgentError("invalid_final")
                        return self._finish(turn.text, db)
                    except AgentError as exc:
                        if str(exc) not in FINAL_ERRORS:
                            raise
                        self.audit.validation_errors.append(str(exc))
                        self.audit.repairs = 1
                        feedback = (
                            "Invalid draft: "
                            + str(exc)
                            + ". Return corrected JSON using the last tool results."
                        )
                        db("message", "assistant", {"repair": str(exc)})
                        messages.append({"role": "user", "content": feedback})
                        repaired = self._model(messages, {}, until, expected=db("expected_reply"))
                        if repaired.calls or repaired.stop != "stop":
                            raise AgentError("invalid_final")
                        try:
                            return self._finish(repaired.text, db)
                        except AgentError as again:
                            if str(again) not in FINAL_ERRORS:
                                raise
                            self.audit.validation_errors.append(str(again))
                            raise AgentError("invalid_final") from None
                if turn.stop != "tools" or not turn.calls:
                    raise AgentError("invalid_provider_response")
                if len(self.audit.calls) + len(turn.calls) > self.limits.tools:
                    raise AgentError("tool_limit")
                validated = []
                for call in turn.calls:
                    try:
                        safe_text(call.id)
                        safe_text(call.name)
                        args = arguments(call)
                        if call.name == "update_preferences" and call.name not in tools:
                            raise AgentError("update_not_authorized")
                        validated.append((args, None))
                    except AgentError as exc:
                        validated.append((None, str(exc)))
                operations = [
                    {
                        "id": c.id,
                        "name": c.name,
                        "arguments": a.model_dump(mode="json", exclude_unset=True) if a else {},
                    }
                    for c, (a, _) in zip(turn.calls, validated)
                ]
                safe_text(json.dumps(operations))
                msg_id = db("message", "assistant", {"requests": operations})
                messages.append({"role": "assistant", "calls": operations})
                for call, (args, error), op in zip(turn.calls, validated, operations):
                    trace_id = db("pending", msg_id, call.id, call.name, op["arguments"])
                    begin = monotonic()
                    signature = (call.name, json.dumps(op["arguments"], sort_keys=True))
                    replay = call.id in seen
                    data = {}
                    retries = 0
                    if replay:
                        prior, data, prior_error = seen[call.id]
                        if prior != signature:
                            error = "call_id_conflict"
                            data = {}
                        else:
                            error = error or prior_error
                    elif not error and last_write and signature == last_write[0]:
                        # A model retry may repeat its last patch under a newly generated ID.
                        replay = True
                        data = last_write[1]
                    elif not error:
                        try:
                            # The retry shares the original tool deadline. Mutations never retry.
                            end = min(until, begin + self.limits.tool_seconds)
                            timeout_code = "deadline" if end == until else "tool_timeout"
                            try:
                                data = worker.call("execute", (call.name, args), end, timeout_code)
                            except AgentError as exc:
                                if (
                                    str(exc) != "read_connection_lost"
                                    or call.name == "update_preferences"
                                ):
                                    raise
                                retries = 1
                                data = worker.call("execute", (call.name, args), end, timeout_code)
                            wire = safe_text(json.dumps(data, ensure_ascii=False))
                            if len(wire.encode()) > 14000:
                                raise AgentError("tool_result_too_large")
                        except AgentError as exc:
                            error = str(exc)
                    latency = round((monotonic() - begin) * 1000)
                    record(
                        "agent.tool",
                        logging.WARNING if error else logging.INFO,
                        tool=call.name if call.name in REGISTRY else "unknown",
                        duration_ms=latency,
                        outcome="failure" if error else "success",
                        error_category=agent_category(error) if error else None,
                        replayed=replay,
                        retries=retries,
                    )
                    if call.id not in seen:
                        seen[call.id] = (signature, data, error)
                    if call.name == "update_preferences" and not replay and not error:
                        last_write = (signature, data)
                    self.audit.calls.append(
                        {
                            "name": call.name,
                            "id": call.id,
                            "error": error,
                            "replayed": replay,
                            "ms": latency,
                        }
                    )
                    if error in ("tool_timeout", "worker_unavailable") and monotonic() < until:
                        worker.close()
                        worker = Worker(self.context)
                        started = False
                    if monotonic() < until:
                        db(
                            "trace",
                            trace_id,
                            conv,
                            call.id,
                            {} if error else data,
                            latency,
                            error,
                            replay,
                            retries,
                        )
                    if error in ("tool_timeout", "deadline", "worker_unavailable"):
                        raise AgentError(error)
                    if error:
                        db("failed_tool", call.name, error)
                        if error in (
                            "database_failure",
                            "operation_failed",
                            "tool_result_too_large",
                            "sensitive_or_invalid_input",
                        ):
                            raise AgentError(error)
                    messages.append(
                        {
                            "role": "tool",
                            "call_id": call.id,
                            "content": json.dumps({"error": error} if error else {"data": data}),
                        }
                    )
                # Once untrusted posting text has reached the model it cannot initiate a write.
                if any(c.name in ("search_jobs", "get_job_details") for c in turn.calls):
                    tools.pop("update_preferences", None)
            raise AgentError("round_limit")
        except AgentError as exc:
            if started and monotonic() < until and worker.process.is_alive():
                try:
                    db("message", "assistant", {"failure": str(exc)})
                except AgentError:
                    pass
            raise
        finally:
            worker.close(grace=min(1.0, max(0, until - monotonic())))

    def _model(self, messages, tools, until, expected=None):
        schema = Draft.model_json_schema()
        if expected is not None:
            # Finalization and repair share the exact outcome checked by Backend.finish.
            schema["properties"]["reply"]["enum"] = [expected]
            instruction = FINAL
            if expected != "results":
                draft = json.dumps({"reply": expected, "matches": []})
                instruction = (
                    f"The tools established this outcome. Return exactly this JSON: {draft}"
                )
            messages = [*messages, {"role": "user", "content": instruction}]
        while True:
            left = until - monotonic()
            if left <= 0:
                raise AgentError("deadline")
            request = ModelRequest(
                messages,
                tools,
                schema,
                min(left, self.limits.provider_seconds),
                self.limits.max_output,
                deadline=until,
            )
            try:
                turn = self.llm.complete(request)
            except RateLimited as exc:
                if expected is not None or self.audit.retries or exc.delay >= until - monotonic():
                    raise
                self.audit.retries += 1
                sleep(exc.delay)
                continue
            except AgentError as exc:
                if (
                    expected is None
                    and self.audit.retries == 0
                    and str(exc) in ("timeout", "network", "provider_unavailable")
                ):
                    self.audit.retries += 1
                    continue
                raise
            if monotonic() >= until:
                raise AgentError("deadline")
            self.audit.usage.append(turn.usage)
            return turn

    @staticmethod
    def _finish(text, db):
        try:
            draft = Draft.model_validate_json(text)
        except ValidationError as exc:
            # Only schema-defined field names are safe to send back in repair instructions.
            path = exc.errors()[0]["loc"]
            field = next(
                (k for k in reversed(path) if k in ("reply", "matches", "id", "source", "quote")),
                None,
            )
            raise AgentError("invalid_draft_" + (field or "schema")) from None
        return db("finish", draft)


FINAL_ERRORS = {
    "invalid_draft_" + k for k in ("schema", "reply", "matches", "id", "source", "quote")
} | {"reply_inconsistent_with_tools", "unauthorized_ids_or_order", "invalid_evidence"}
