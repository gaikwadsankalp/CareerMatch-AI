"""Historical-corpus C8 rehearsal. All model decisions in this entry point are scripted."""

import json

from sqlalchemy.orm import Session

from app.agent.llm_client import FakeLLM, ModelTurn, ToolRequest
from app.agent.loop import Agent
from app.agent.tools import ToolContext
from app.db.models import User
from app.db.session import engine
from scripts.verify_agent import CASES, disposable_identity_database, verify, verify_persistence


def tool(name, arguments, call_id):
    request = ToolRequest(id=call_id, name=name, arguments=json.dumps(arguments))
    return ModelTurn(stop="tools", calls=[request])


def draft(request):
    last = json.loads(next(m["content"] for m in reversed(request.messages) if m["role"] == "tool"))
    rows = last.get("data", {}).get("results")
    matches = []
    if "error" in last:
        intent = "unsupported_remote"
    elif rows is None:
        intent = "details"
    else:
        intent = "results" if rows else "empty"
        matches = [{"id": r["id"], **r["evidence"][0]} for r in rows]
    return ModelTurn(stop="stop", text=json.dumps({"reply": intent, "matches": matches}))


def main():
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
    with disposable_identity_database() as memory:
        for case, turns in enumerate(CASES, 1):
            with Session(memory) as session, session.begin():
                user = User(api_key_hash="disposable-offline-agent")
                session.add(user)
                session.flush()
                uid = user.id
            conv = prior = None
            for turn, (prompt, write, required) in enumerate(turns, 1):
                script = []
                if write:
                    script.append(tool("update_preferences", patches[case, turn], "update"))
                args = {"query": queries[case - 1], "limit": 2}
                if required == "get_job_details":
                    args = {"job_id": prior}
                script.extend([tool(required, args, "read"), ModelTurn(stop="finalize"), draft])
                agent = Agent(FakeLLM(script), ToolContext(memory.url, engine.url))
                prompt = prompt.format(job_id=prior)
                result = agent.run(uid, prompt, conv, allow_updates=write)
                violations, evidence = verify(
                    case, turn, uid, required, result, agent, memory, prior, jobs=engine
                )
                if violations or not evidence:
                    raise RuntimeError("historical verification failed")
                persistence = verify_persistence(
                    memory, uid, prompt, result, agent.audit.calls, turn
                )
                conv = result.conversation_id
                ids = [r.id for r in result.matches]
                if ids:
                    prior = ids[0]
                print(
                    json.dumps(
                        {
                            "case": case,
                            "turn": turn,
                            "model": "FakeLLM",
                            "ids": ids,
                            "version": result.preferences_version,
                            "violations": violations,
                            "evidence": evidence,
                            **persistence,
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
