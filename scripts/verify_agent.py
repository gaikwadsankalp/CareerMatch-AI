"""Explicit five-conversation live acceptance run. Requires ignored, persistent audit storage."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.agent.groq_client import MAX_REQUESTS, MAX_TOKENS, MODEL, GroqClient
from app.agent.llm_client import AgentError
from app.agent.loop import Agent
from app.agent.tools import ToolContext
from app.db.models import Conversation, Job, Message, PreferenceVersion, ToolCall, User
from app.db.session import engine
from app.services.embeddings import LocalEmbeddingClient, embed_jobs
from app.services.ranking import validate_evidence
from scripts.synthetic_jobs import POSTINGS


@contextmanager
def disposable_identity_database():
    name = "careermatch_test_" + uuid4().hex
    url = engine.url.set(database=name)
    memory = create_engine(url)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as admin:
        admin.exec_driver_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
        try:
            env = dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False))
            env.pop("GROQ_API_KEY", None)
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                env=env,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            yield memory
        finally:
            memory.dispose()
            admin.exec_driver_sql(f'DROP DATABASE "{name}"')


def prepare_synthetic_corpus(database, encoder):
    name = database.url.database or ""
    if not re.fullmatch(r"careermatch_test_[0-9a-f]{32}", name):
        raise AgentError("disposable_database_required")
    with Session(database) as s, s.begin():
        if s.scalar(select(func.current_database())) != name:
            raise AgentError("disposable_database_required")
        if s.scalar(select(func.count()).select_from(Job)):
            raise AgentError("empty_database_required")
        for index, row in enumerate(POSTINGS, 1):
            content = row._asdict()
            digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
            s.add(Job(**content, source_id=f"c8-synthetic:{index}", content_hash=digest))
    stats = embed_jobs(database, encoder)
    if stats.embedded != len(POSTINGS) or stats.failed or stats.deferred:
        raise AgentError("synthetic_embedding_failed")
    return ToolContext(database.url, database.url), stats.embedded


CASES = [
    [("Find two historical Java backend opportunities.", False, "search_jobs")],
    [
        (
            "Save the exact role label 'Java Backend developer' and find two Java backend jobs.",
            True,
            "search_jobs",
        ),
        (
            "Now permanently exclude Contract work and search again for two Java backend jobs.",
            True,
            "search_jobs",
        ),
    ],
    [
        (
            "Set my minimum annual USD salary to 100000 and require the recorded skill "
            "Information Technology. Search for two software engineering jobs.",
            True,
            "search_jobs",
        )
    ],
    [
        ("Find two full stack engineer postings.", False, "search_jobs"),
        (
            "Look up the details of posting {job_id} from your previous answer.",
            False,
            "get_job_details",
        ),
    ],
    [
        (
            "Save remote work as required and search for two remote software jobs.",
            True,
            "search_jobs",
        )
    ],
]


def verify(case, turn, user, required, result, agent, memory, prior_id, *, jobs=None):
    called = [c["name"] for c in agent.audit.calls if not c["replayed"]]
    successful = [c["name"] for c in agent.audit.calls if not c["error"] and not c["replayed"]]
    if required not in called or (case != 5 and required not in successful):
        raise AgentError("expected_tool_missing")
    with Session(memory) as s:
        row = s.scalar(
            select(PreferenceVersion)
            .where(PreferenceVersion.user_id == user)
            .order_by(PreferenceVersion.version.desc())
            .limit(1)
        )
        version = row.version if row else 0
        prefs = row.prefs if row else {}
    expected_version = turn if case == 2 else int(case in (3, 5))
    if result.preferences_version != version or version != expected_version:
        raise AgentError("version_check_failed")
    if case in (2, 3, 5):
        if "update_preferences" not in successful or called.index(
            "update_preferences"
        ) >= called.index("search_jobs"):
            raise AgentError("expected_update_before_search")
        if case == 2 and (
            "Java Backend developer" not in prefs["roles"]
            or (
                turn == 2
                and {"field": "work_type", "value": "Contract"} not in prefs["dealbreakers"]
            )
        ):
            raise AgentError("role_or_exclusion_missing")
        if case == 3 and (
            prefs["min_salary"] != 100000
            or "Information Technology" not in prefs["must_have_skills"]
        ):
            raise AgentError("salary_or_skill_missing")
        if case == 5 and (
            prefs["remote"] is not True
            or result.matches
            or "cannot verify" not in result.reply
            or not any(c["error"] == "unsupported_remote_constraint" for c in agent.audit.calls)
        ):
            raise AgentError("remote_check_failed")
    if required == "get_job_details":
        if result.matches or f"posting {prior_id}:" not in result.reply:
            raise AgentError("details_check_failed")
    elif case != 5 and not 1 <= len(result.matches) <= 2:
        raise AgentError("unexpected_match_count")
    violations = 0
    evidence_ok = True
    with Session(memory if jobs is None else jobs) as s:
        if required == "get_job_details":
            detail = s.get(Job, prior_id)
            if (
                detail is None
                or detail.title not in result.reply
                or (detail.company and detail.company not in result.reply)
            ):
                raise AgentError("detail_metadata_mismatch")
        for match in result.matches:
            job = s.get(Job, match.id)
            if job is None or not job.is_active:
                violations += 1
                continue
            if case == 2 and turn == 2 and job.work_type in ("Contract", None):
                violations += 1
            if case == 3 and (
                job.salary_min is None
                or job.salary_min < 100000
                or "Information Technology" not in (job.skills or [])
            ):
                violations += 1
            evidence_ok &= bool(match.evidence) and all(
                validate_evidence(q, job.title, job.description) for q in match.evidence
            )
    return violations, evidence_ok


def verify_persistence(database, user, message, result, calls, turn):
    with Session(database) as s:
        conv = s.get(Conversation, result.conversation_id)
        if conv is None or conv.user_id != user:
            raise AgentError("conversation_owner_mismatch")
        rows = s.scalars(
            select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)
        ).all()
        inputs = [r for r in rows if r.role == "user"]
        if (
            len(inputs) != turn
            or inputs[-1].content != {"text": message}
            or rows[-1].content != {"final": result.model_dump(mode="json")}
        ):
            raise AgentError("persisted_turn_mismatch")
        traces = s.scalars(
            select(ToolCall)
            .join(Message)
            .where(Message.conversation_id == conv.id, Message.id > inputs[-1].id)
            .order_by(ToolCall.id)
        ).all()
        tool_messages = [r.content for r in rows if r.role == "tool" and r.id > inputs[-1].id]
        if len(traces) != len(calls) or len(tool_messages) != len(calls):
            raise AgentError("trace_count_mismatch")
        for trace, saved, call in zip(traces, tool_messages, calls, strict=True):
            if (
                json.loads(trace.result_summary) != saved
                or saved["call_id"] != call["id"]
                or trace.name != call["name"]
                or trace.error != call["error"]
                or saved["replayed"] != call["replayed"]
            ):
                raise AgentError("persisted_trace_mismatch")
        return {"conversation_messages": len(rows), "turn_traces": len(traces)}


def run(audit, client, first_case=1):
    with disposable_identity_database() as memory:
        context, count = prepare_synthetic_corpus(memory, LocalEmbeddingClient())
        audit.write(
            json.dumps(
                {
                    "corpus": "original_synthetic",
                    "jobs": count,
                    "current_embeddings": count,
                    "encoder": LocalEmbeddingClient.model_id,
                }
            )
            + "\n"
        )
        audit.flush()
        agent = Agent(client, context)
        for case, turns in enumerate(CASES, 1):
            if case < first_case:
                continue
            with Session(memory) as s, s.begin():
                user = User(api_key_hash="disposable-live-agent")
                s.add(user)
                s.flush()
                uid = user.id
            conv = None
            prior = None
            for turn, (message, write, required) in enumerate(turns, 1):
                message = message.format(job_id=prior)
                record = {
                    "case": case,
                    "turn": turn,
                    "input": message,
                    "model": MODEL,
                    "provider": "GroqCloud",
                }
                start = monotonic()
                usage_start = len(client.usage)
                rate_start = len(client.rate_events)
                calls_before = client.attempts
                try:
                    result = agent.run(uid, message, conv, allow_updates=write)
                    if conv is not None and conv != result.conversation_id:
                        raise AgentError("conversation_discontinuity")
                    conv = result.conversation_id
                    bad, evidence_ok = verify(
                        case, turn, uid, required, result, agent, memory, prior
                    )
                    record.update(
                        version=result.preferences_version,
                        ids=[r.id for r in result.matches],
                        hard_violations=bad,
                        evidence_valid=evidence_ok,
                        structured_valid=True,
                        persistence=verify_persistence(
                            memory, uid, message, result, agent.audit.calls, turn
                        ),
                    )
                    if bad or not evidence_ok:
                        raise AgentError("live_validation_failed")
                    if result.matches:
                        prior = result.matches[0].id
                except AgentError as exc:
                    record["failure"] = str(exc)
                    record.setdefault("structured_valid", None)
                    record.setdefault("evidence_valid", None)
                    record.setdefault("hard_violations", None)
                finally:
                    record.update(
                        seconds=round(monotonic() - start, 3),
                        tools=agent.audit.calls,
                        repairs=agent.audit.repairs,
                        validation_errors=agent.audit.validation_errors,
                        retries=agent.audit.retries,
                        provider_attempts=client.attempts - calls_before,
                        usage=client.usage[usage_start:],
                        finalizations=agent.audit.finalizations,
                        rate_events=client.rate_events[rate_start:],
                        quota_headers=client.headers,
                        cumulative_tokens_used_or_reserved=client.tokens,
                    )
                    line = json.dumps(record)
                    audit.write(line + "\n")
                    audit.flush()
                    print(line, flush=True)
                if "failure" in record:
                    return False
    return True


def next_ledger(directory, client, resume):
    # Every reviewed attempt has an exclusive file. Concurrent launches contend on open("x").
    path = directory / "c8-groq-synthetic-live.jsonl"
    case = 1
    index = 1
    while path.exists():
        if not resume:
            raise SystemExit("Review the existing live ledger before resuming a failed case.")
        if path.stat().st_size > 1_000_000:
            raise SystemExit("Cannot verify the prior live ledger.")
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        if not rows or not rows[-1].get("failure") or rows[0].get("model") != MODEL:
            raise SystemExit("The previous run completed or has an uncertain outcome.")
        client.attempts += sum(r.get("provider_attempts", 0) for r in rows)
        client.tokens = rows[-1]["cumulative_tokens_used_or_reserved"]
        case = rows[-1]["case"]
        index += 1
        path = directory / f"c8-groq-synthetic-live-{index}.jsonl"
    if resume and index == 1:
        raise SystemExit("There is no reviewed failure to resume.")
    planned = sum(3 + int(write) for turns in CASES[case - 1 :] for _, write, _ in turns)
    if client.attempts + planned > client.request_limit or client.tokens >= client.token_limit:
        raise SystemExit("Insufficient remaining budget to complete the conversations.")
    return path, case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-five", action="store_true", required=True)
    parser.add_argument(
        "--confirmed-free",
        action="store_true",
        help="Owner verified this key's organization is Free",
    )
    parser.add_argument("--resume-reviewed-failure", action="store_true")
    parser.add_argument("--rpm", type=int)
    parser.add_argument("--tpm", type=int)
    parser.add_argument("--remaining-daily-requests", type=int)
    parser.add_argument("--remaining-daily-tokens", type=int)
    args = parser.parse_args()
    if not os.getenv("GROQ_API_KEY"):
        raise SystemExit("GROQ_API_KEY is missing. No live request was made.")
    if not args.confirmed_free:
        raise SystemExit("Confirm Free tier, project limits and remaining daily quota.")
    if (
        not args.rpm
        or args.rpm < 1
        or not args.tpm
        or args.tpm < 1
        or (args.remaining_daily_requests or 0) < MAX_REQUESTS
        or (args.remaining_daily_tokens or 0) < MAX_TOKENS
    ):
        raise SystemExit(
            "Verify org limits and remaining quota for 40 attempts and 100,000 tokens."
        )
    client = GroqClient(rpm=args.rpm, tpm=args.tpm)
    directory = Path("/audit")
    if not any(
        line.split()[4] == "/audit"
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
    ):
        raise SystemExit("Mount the ignored local data directory at /audit for the live ledger.")
    path, first_case = next_ledger(directory, client, args.resume_reviewed_failure)
    try:
        ledger = path.open("x", encoding="utf-8")
    except FileExistsError:
        raise SystemExit(
            "A C8 live ledger exists. Review the prior run before authorizing more usage."
        ) from None
    with ledger:
        ledger.write(
            json.dumps(
                {
                    "provider": "GroqCloud",
                    "model": MODEL,
                    "carried_attempts": client.attempts,
                    "carried_tokens": client.tokens,
                    "first_case": first_case,
                    "confirmed_free": args.confirmed_free,
                    "request_cap": MAX_REQUESTS,
                    "token_cap": MAX_TOKENS,
                    "rpm": args.rpm,
                    "tpm": args.tpm,
                    "remaining_daily_requests": args.remaining_daily_requests,
                    "remaining_daily_tokens": args.remaining_daily_tokens,
                }
            )
            + "\n"
        )
        ledger.flush()
        if not run(ledger, client, first_case):
            raise SystemExit("Live acceptance incomplete. See the bounded ledger.")


if __name__ == "__main__":
    main()
