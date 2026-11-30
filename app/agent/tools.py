"""Allowlisted tool operations and short-lived conversation transactions."""

import json
import os
import re
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import URL, create_engine, select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.agent.llm_client import AgentError
from app.db.models import Conversation, Job, Message, PreferenceVersion, ToolCall, User
from app.schemas.chat import ChatResult, Draft
from app.schemas.preferences import PreferencePatch
from app.schemas.search import SearchFilters, SearchRequest
from app.services.embeddings import LocalEmbeddingClient
from app.services.memory import UnknownUser, _latest, patch_preferences
from app.services.ranking import (
    UnsupportedRemote,
    hard_conditions,
    personalized_search,
    validate_evidence,
)
from app.services.retrieval import EmbeddingUnavailable, _conditions


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=3, ge=1, le=5)
    filters: SearchFilters = Field(default_factory=SearchFilters)

    def request(self):
        return SearchRequest(**self.model_dump(), use_preferences=True)


class DetailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    job_id: int = Field(gt=0, le=2**63 - 1)


REGISTRY = {
    "update_preferences": PreferencePatch,
    "search_jobs": SearchArgs,
    "get_job_details": DetailArgs,
}
SECRET_PATTERN = re.compile(
    r"(?:cmk_|sk-|gsk_|github_pat_|ghp_|hf_)[A-Za-z0-9_-]{16,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY|Bearer\s+\S{8,}",
    re.I,
)


def safe_text(text):
    if (
        "\x00" in text
        or SECRET_PATTERN.search(text)
        or any(
            value and value in text
            for value in (os.getenv("GROQ_API_KEY"), os.getenv("POSTGRES_PASSWORD"))
        )
    ):
        raise AgentError("sensitive_or_invalid_input")
    try:
        text.encode("utf-8")
    except UnicodeError:
        raise AgentError("invalid_text") from None
    return text


def arguments(call):
    if call.name not in REGISTRY:
        raise AgentError("unknown_tool")
    try:
        args = REGISTRY[call.name].model_validate_json(safe_text(call.arguments))
        safe_text(json.dumps(args.model_dump(mode="json"), ensure_ascii=False))
        if isinstance(args, SearchArgs):
            args.request()
        if isinstance(args, PreferencePatch) and not args.model_fields_set:
            raise AgentError("empty_patch")
        return args
    except ValidationError:
        raise AgentError("invalid_arguments") from None


@dataclass(repr=False)
class ToolContext:
    memory_url: URL
    jobs_url: URL
    encoder_factory: object = LocalEmbeddingClient

    def __call__(self):
        return Backend(self)


class Backend:
    def __init__(self, context):
        options = dict(
            poolclass=NullPool,
            connect_args={
                "connect_timeout": 5,
                "options": "-c statement_timeout=15000 -c lock_timeout=5000",
            },
        )
        self.memory = create_engine(context.memory_url, **options)
        self.jobs = (
            self.memory
            if context.jobs_url == context.memory_url
            else create_engine(context.jobs_url, **options)
        )
        self.encoder = context.encoder_factory()
        self.candidates = None
        self.detail = None
        self.state = "help"
        self.write_error = False

    def session(self):
        return Session(
            self.jobs,
            binds={
                m: self.memory for m in (User, PreferenceVersion, Conversation, Message, ToolCall)
            },
        )

    def start(self, user_id, conversation_id, text):
        if not isinstance(user_id, UUID):
            raise AgentError("unknown_user")
        with self.session() as s, s.begin():
            if s.scalar(select(User.id).where(User.id == user_id)) is None:
                raise AgentError("unknown_user")
            if conversation_id is None:
                conv = Conversation(user_id=user_id)
                s.add(conv)
                s.flush()
                conversation_id = conv.id
            elif (
                s.scalar(
                    select(Conversation.id).where(
                        Conversation.id == conversation_id, Conversation.user_id == user_id
                    )
                )
                is None
            ):
                raise AgentError("conversation_unavailable")
            self.user = user_id
            self.conv = conversation_id
            history = []
            rows = s.execute(
                select(Message.role, Message.content)
                .where(
                    Message.conversation_id == self.conv, Message.role.in_(["user", "assistant"])
                )
                .order_by(Message.id.desc())
                .limit(24)
            ).all()
            for role, content in reversed(rows):
                if "text" in content and role == "user":
                    history.append({"role": role, "content": content["text"][:1200]})
                elif "final" in content:
                    final = content["final"]
                    brief = {
                        "reply": final["reply"][:800],
                        "jobs": [(j["id"], j["title"][:120]) for j in final["matches"]],
                    }
                    history.append({"role": "assistant", "content": json.dumps(brief)})
            snapshot = _latest(s, user_id, lock=False)
            self.version = snapshot.version
            s.add(Message(conversation_id=self.conv, role="user", content={"text": text}))
            return self.conv, history[-8:], snapshot.model_dump(mode="json")

    def message(self, role, content):
        with self.session() as s, s.begin():
            msg = Message(conversation_id=self.conv, role=role, content=content)
            s.add(msg)
            s.flush()
            return msg.id

    def pending(self, message_id, call_id, name, args):
        with self.session() as s, s.begin():
            trace = ToolCall(
                message_id=message_id,
                name=name,
                args=args,
                result_summary=json.dumps({"call_id": call_id, "state": "pending"}),
            )
            s.add(trace)
            s.flush()
            return trace.id

    def trace(self, trace_id, conv, call_id, data, latency, error, replayed, retries):
        summary = {"call_id": call_id, "replayed": replayed, "retries": retries, "error": error}
        if "version" in data:
            summary["version"] = data["version"]
        if "results" in data:
            summary["ids"] = [r["id"] for r in data["results"]]
        if "id" in data:
            summary["id"] = data["id"]
        with self.session() as s, s.begin():
            trace = s.get(ToolCall, trace_id)
            trace.result_summary = json.dumps(summary)
            trace.latency_ms = None if replayed else latency
            trace.error = error
            s.add(Message(conversation_id=conv, role="tool", content=summary))

    def failed_tool(self, name, code):
        if name == "update_preferences":
            self.write_error = True
        self.candidates = None
        self.detail = None
        self.state = (
            "unsupported_remote" if code == "unsupported_remote_constraint" else "tool_error"
        )

    def execute(self, name, args):
        try:
            with self.session() as s:
                if name == "update_preferences":
                    snap = patch_preferences(s, self.user, args)
                    self.write_error = False
                    self.version = snap.version
                    self.candidates = None
                    self.detail = None
                    self.state = "updated"
                    return snap.model_dump(mode="json")
                if name == "search_jobs":
                    self.filters = args.filters
                    self.candidates = personalized_search(
                        s, args.request(), self.encoder, self.user
                    )
                    self.version = self.candidates.preference_version
                    self.state = "results" if self.candidates.results else "empty"
                    rows = []
                    for r in self.candidates.results:
                        info = r.model_dump(
                            mode="json",
                            include={
                                "id",
                                "title",
                                "company",
                                "location",
                                "work_type",
                                "seniority",
                                "salary_min",
                                "salary_max",
                                "rank",
                                "personalized_score",
                                "evidence",
                            },
                        )
                        info["skills"] = None if r.skills is None else r.skills[:16]
                        rows.append(info)
                    return {"version": self.version, "results": rows}
                if name == "get_job_details":
                    row = (
                        s.execute(
                            select(
                                Job.id,
                                Job.title,
                                Job.company,
                                Job.location,
                                Job.work_type,
                                Job.seniority,
                                Job.salary_min,
                                Job.salary_max,
                                Job.skills,
                                Job.description,
                            ).where(Job.is_active, Job.id == args.job_id)
                        )
                        .mappings()
                        .one_or_none()
                    )
                    if row is None:
                        raise AgentError("job_unavailable")
                    self.detail = {k: v for k, v in row.items() if k != "description"}
                    for k in ("salary_min", "salary_max"):
                        v = self.detail[k]
                        self.detail[k] = None if v is None else str(v)
                    self.detail["skills"] = (
                        (row["skills"] or [])[:16] if row["skills"] is not None else None
                    )
                    self.detail["excerpt"] = (row["description"] or "")[:240]
                    self.state = "details"
                    return self.detail
                raise AgentError("unknown_tool")
        except UnsupportedRemote:
            raise AgentError("unsupported_remote_constraint") from None
        except UnknownUser:
            raise AgentError("unknown_user") from None
        except ValidationError:
            raise AgentError("invalid_preferences") from None
        except EmbeddingUnavailable:
            raise AgentError("embedding_unavailable") from None
        except OperationalError as exc:
            if name != "update_preferences" and exc.connection_invalidated:
                raise AgentError("read_connection_lost") from None
            raise AgentError("database_failure") from None
        except SQLAlchemyError:
            raise AgentError("database_failure") from None

    def expected_reply(self):
        return "tool_error" if self.write_error else self.state

    def finish(self, draft: Draft):
        with self.session() as s, s.begin():
            snap = _latest(s, self.user, lock=True)
            if self.version != snap.version:
                raise AgentError("stale_preferences")
            if draft.reply != self.expected_reply() or bool(draft.matches) != (
                draft.reply == "results"
            ):
                raise AgentError("reply_inconsistent_with_tools")
            matches = []
            if draft.matches:
                base = self.candidates.results if self.candidates else []
                if [m.id for m in draft.matches] != [r.id for r in base[: len(draft.matches)]]:
                    raise AgentError("unauthorized_ids_or_order")
                for item, r in zip(draft.matches, base):
                    job = s.scalar(
                        select(Job)
                        .where(
                            Job.id == r.id,
                            *_conditions(self.filters),
                            *hard_conditions(snap.preferences),
                        )
                        .with_for_update(read=True)
                    )
                    if job is None or any(
                        getattr(job, f) != getattr(r, f)
                        for f in (
                            "source_id",
                            "title",
                            "company",
                            "location",
                            "work_type",
                            "seniority",
                            "salary_min",
                            "salary_max",
                            "skills",
                        )
                    ):
                        raise AgentError("stale_job")
                    evidence = next(
                        (q for q in r.evidence if (q.source, q.quote) == (item.source, item.quote)),
                        None,
                    )
                    if evidence is None or not validate_evidence(
                        evidence, job.title, job.description
                    ):
                        raise AgentError("invalid_evidence")
                    matches.append(r)
            replies = {
                "results": "Here are eligible historical postings in ranked order.",
                "empty": "No eligible historical postings were returned.",
                "updated": "Your requested preferences were saved.",
                "unsupported_remote": "These records cannot verify remote or non-remote work.",
                "tool_error": "The requested tool operation did not succeed.",
                "help": "I can search historical jobs, save preferences, or look up details.",
            }
            if draft.reply == "details":
                d = self.detail
                reply = f"Historical posting {d['id']}: {d['title']}. " + " ".join(
                    f"{k}: {d[k]}."
                    for k in ("company", "location", "work_type", "seniority")
                    if d[k]
                )
            else:
                reply = (
                    "The preference update did not succeed."
                    if self.write_error
                    else replies[draft.reply]
                )
            result = ChatResult(
                conversation_id=self.conv,
                reply=reply,
                matches=matches,
                preferences_version=snap.version,
            )
            body = result.model_dump(mode="json")
            safe_text(json.dumps(body, ensure_ascii=False))
            s.add(Message(conversation_id=self.conv, role="assistant", content={"final": body}))
            return result
