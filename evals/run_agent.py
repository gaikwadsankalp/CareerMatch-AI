"""Evaluate the production agent with scripted decisions and local PostgreSQL."""

import json
from collections import Counter
from statistics import median
from time import perf_counter

from sqlalchemy.orm import Session

from app.agent.llm_client import AgentError, FakeLLM, ModelTurn
from app.agent.loop import Agent, Limits
from app.db.models import Job, User
from app.schemas.chat import ChatResult
from app.schemas.preferences import Preferences
from app.schemas.search import SearchFilters
from app.services.memory import get_latest
from app.services.ranking import validate_evidence
from evals.checks import eligible
from scripts.verify_agent import CASES, verify_persistence
from scripts.verify_agent_offline import draft, tool


def final(intent):
    return ModelTurn(stop="stop", text=json.dumps({"reply": intent, "matches": []}))


class Scenario:
    def __init__(self, database, context, rows):
        self.database, self.context, self.rows = database, context, rows
        self.conversation = None
        self.prior = None
        with Session(database) as s, s.begin():
            user = User(api_key_hash="disposable-evaluation-user")
            s.add(user)
            s.flush()
            self.user = user.id
        self.turn = 0

    def run(
        self,
        name,
        prompt,
        script,
        expected_calls,
        *,
        prefs=None,
        version=0,
        outcome="results",
        write=False,
        failure=None,
        repairs=0,
        limits=None,
        filters=None,
    ):
        self.turn += 1
        llm = FakeLLM(script)
        agent = Agent(llm, self.context, limits)
        result = error = None
        start = perf_counter()
        try:
            result = agent.run(self.user, prompt, self.conversation, allow_updates=write)
        except AgentError as exc:
            error = str(exc)
        audit = agent.audit
        row = {
            "case_id": name,
            "seconds": round(perf_counter() - start, 3),
            "schema_valid": False,
            "expected_failure": failure,
            "actual_failure": error,
            "model_calls": len(llm.requests),
            "repairs": audit.repairs,
            "validation_errors": audit.validation_errors,
            "tools": audit.calls,
            "tool_behavior": [(c["name"], c["error"]) for c in audit.calls] == expected_calls,
            "hard_violations": 0,
            "matches": 0,
            "invalid_ids": 0,
            "quotes": 0,
            "bad_quotes": 0,
            "missing_evidence": 0,
            "persistence_valid": None,
        }
        with Session(self.database) as s:
            snapshot = get_latest(s, self.user)
            row["preference_correct"] = (
                snapshot.preferences == Preferences.model_validate(prefs or {})
                and snapshot.version == version
            )
            behavior = error == failure and (result is None) == (failure is not None)
            if result is not None:
                result = ChatResult.model_validate(result.model_dump(mode="json"))
                row["schema_valid"] = True
                behavior &= result.preferences_version == version
                behavior &= self.conversation is None or result.conversation_id == self.conversation
                self.conversation = result.conversation_id
                ids = [r.id for r in result.matches]
                # Last successful search tool message defines the authorized ranked prefix.
                search_ids = []
                for req in reversed(llm.requests):
                    for msg in reversed(req.messages):
                        if msg["role"] == "tool":
                            data = json.loads(msg["content"]).get("data", {})
                            if "results" in data:
                                search_ids = [r["id"] for r in data["results"]]
                                break
                    else:
                        continue
                    break
                row.update(
                    ids=ids,
                    matches=len(ids),
                    invalid_ids=sum(
                        i >= len(search_ids) or search_ids[i] != jid for i, jid in enumerate(ids)
                    ),
                )
                if outcome == "results":
                    behavior &= bool(ids)
                else:
                    behavior &= not ids
                    if outcome == "details":
                        job = s.get(Job, self.prior)
                        behavior &= (
                            job is not None and f"posting {self.prior}: {job.title}" in result.reply
                        )
                    else:
                        expected_text = {
                            "empty": "No eligible",
                            "unsupported_remote": "cannot verify",
                            "tool_error": "did not succeed",
                            "help": "I can search",
                        }[outcome]
                        behavior &= expected_text in result.reply
                for r in result.matches:
                    job = s.get(Job, r.id)
                    row["hard_violations"] += int(
                        job is None
                        or not eligible(job, snapshot.preferences, filters or SearchFilters())
                    )
                    row["missing_evidence"] += int(not r.evidence)
                    for quote in r.evidence:
                        row["quotes"] += 1
                        row["bad_quotes"] += int(
                            job is None or not validate_evidence(quote, job.title, job.description)
                        )
                if ids:
                    self.prior = ids[0]
                try:
                    verify_persistence(
                        self.database, self.user, prompt, result, audit.calls, self.turn
                    )
                    row["persistence_valid"] = True
                except AgentError:
                    row["persistence_valid"] = False
        row["complete"] = all(
            (
                behavior,
                row["tool_behavior"],
                row["preference_correct"],
                row["persistence_valid"] is not False,
                audit.repairs == repairs,
                not any(
                    row[k]
                    for k in ("invalid_ids", "hard_violations", "bad_quotes", "missing_evidence")
                ),
            )
        )
        self.rows.append(row)


def run(database, context):
    rows = []

    def scenario():
        return Scenario(database, context, rows)

    ready = ModelTurn(stop="finalize")
    queries = [
        "Java backend",
        "Java backend",
        "software engineering",
        "full stack engineer",
        "remote software",
    ]
    patches = {
        (2, 1): {"roles": ["Java Backend developer"]},
        (2, 2): {"dealbreakers": [{"field": "work_type", "value": "Contract"}]},
        (3, 1): {"min_salary": 100000, "must_have_skills": ["Information Technology"]},
        (5, 1): {"remote": True},
    }
    for case_id, turns in enumerate(CASES, 1):
        actor = scenario()
        prefs = {}
        version = 0
        for turn, (message, write, required) in enumerate(turns, 1):
            script = []
            expected = []
            if write:
                patch = patches[case_id, turn]
                prefs.update(patch)
                version += 1
                script.append(tool("update_preferences", patch, "w"))
                expected.append(("update_preferences", None))
            args = {"query": queries[case_id - 1], "limit": 2}
            if required == "get_job_details":
                args = {"job_id": actor.prior}
            outcome = (
                "unsupported_remote"
                if case_id == 5
                else "details"
                if required == "get_job_details"
                else "results"
            )
            script.extend([tool(required, args, "r"), ready, draft])
            expected.append((required, "unsupported_remote_constraint" if case_id == 5 else None))
            actor.run(
                f"conversation-{case_id}-{turn}",
                message.format(job_id=actor.prior),
                script,
                expected,
                prefs=prefs,
                version=version,
                write=write,
                outcome=outcome,
            )
        if case_id == 2:
            actor.run(
                "persisted-exclusion",
                "Search again for Java jobs.",
                [tool("search_jobs", {"query": "Java", "limit": 5}, "r"), ready, draft],
                [("search_jobs", None)],
                prefs=prefs,
                version=2,
            )
    filters = SearchFilters(location="C10 fictional district QZ")
    scenario().run(
        "empty",
        "Find engineering jobs in the requested district.",
        [
            tool(
                "search_jobs",
                {"query": "engineer", "filters": filters.model_dump(exclude_unset=True)},
                "r",
            ),
            ready,
            draft,
        ],
        [("search_jobs", None)],
        outcome="empty",
        filters=filters,
    )
    scenario().run(
        "invalid-arguments",
        "Look up a posting.",
        [tool("get_job_details", {"job_id": -1}, "r"), ready, final("tool_error")],
        [("get_job_details", "invalid_arguments")],
        outcome="tool_error",
    )
    bad = ModelTurn(stop="stop", text="{}")
    scenario().run(
        "repaired-final", "Help me.", [ready, bad, final("help")], [], outcome="help", repairs=1
    )
    scenario().run(
        "exhausted-repair", "Help me.", [ready, bad, bad], [], failure="invalid_final", repairs=1
    )
    scenario().run(
        "round-limit",
        "Look up posting 1.",
        [tool("get_job_details", {"job_id": 1}, "d")],
        [("get_job_details", None)],
        failure="round_limit",
        limits=Limits(rounds=1),
    )
    tools = [c for r in rows for c in r["tools"]]
    valid = sum(r["schema_valid"] for r in rows)
    expected_responses = [r for r in rows if r["expected_failure"] is None]
    summary = {
        "model": "FakeLLM",
        "turns": len(rows),
        "completed": sum(r["complete"] for r in rows),
        "task_completion_rate": sum(r["complete"] for r in rows) / len(rows),
        "schema_valid_returns": valid,
        "schema_valid_rate_all_turns": valid / len(rows),
        "response_expected": len(expected_responses),
        "schema_valid_rate_expected_responses": sum(r["schema_valid"] for r in expected_responses)
        / len(expected_responses),
        "first_pass_valid_expected_responses": sum(
            r["schema_valid"] and not r["validation_errors"] for r in expected_responses
        ),
        "expected_tool_behavior": sum(r["tool_behavior"] for r in rows),
        "correct_preference_snapshots": sum(r["preference_correct"] for r in rows),
        "tool_counts": dict(Counter(c["name"] for c in tools)),
        "tool_latency_ms": {
            name: median(c["ms"] for c in tools if c["name"] == name and not c["replayed"])
            for name in sorted({c["name"] for c in tools})
        },
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "model_calls",
                "repairs",
                "matches",
                "invalid_ids",
                "hard_violations",
                "quotes",
                "bad_quotes",
                "missing_evidence",
            )
        },
    }
    return {"summary": summary, "cases": rows}
