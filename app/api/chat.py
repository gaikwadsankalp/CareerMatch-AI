import re
from contextlib import contextmanager
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent.llm_client import AgentError, LLMClient
from app.agent.loop import Agent
from app.agent.tools import ToolContext, safe_text
from app.api.dependencies import get_session
from app.api.deps import require_user_id
from app.api.limits import RateLimiter, get_limiter
from app.db.models import Conversation
from app.schemas.chat import ChatRequest, ChatResult

router = APIRouter()
_active = set()
_lock = Lock()
# Only the authenticated user's current message can grant this turn's write permission.
_WRITE_COMMAND = re.compile(
    r"^\s*(?:please\s+)?(?:(?:update|set|save|change)\s+my\s+preferences?"
    r"(?:\s+to\s+|\s*:\s*)|permanently\s+(?:exclude|require|prefer)\s+)\S",
    re.IGNORECASE,
)


@contextmanager
def conversation_turn(user_id, conversation_id):
    if conversation_id is None:
        yield
        return
    key = (user_id, conversation_id)
    with _lock:
        if key in _active:
            raise HTTPException(409, detail={"code": "conversation_busy"})
        _active.add(key)
    try:
        yield
    finally:
        with _lock:
            _active.remove(key)


def get_chat_model() -> LLMClient | None:
    # The approved Groq scope is the isolated synthetic verifier, never public HTTP traffic.
    return None


def get_chat_context(session: Session = Depends(get_session)):
    url = session.get_bind().url
    return ToolContext(url, url)


def agent_failure(error):
    code = str(error)
    if code == "operation_failed":
        return HTTPException(500, detail={"code": "internal_error"})
    if code == "conversation_unavailable":
        return HTTPException(404, detail={"code": code})
    if code in ("deadline", "timeout", "tool_timeout"):
        return HTTPException(504, detail={"code": "chat_timeout"})
    if code in ("stale_preferences", "stale_job"):
        return HTTPException(409, detail={"code": "chat_state_changed"})
    if code in ("sensitive_or_invalid_input", "invalid_text", "invalid_message"):
        return HTTPException(422, detail={"code": "invalid_message"})
    if code in ("invalid_final", "invalid_provider_response", "unsupported_completion"):
        return HTTPException(502, detail={"code": "invalid_agent_response"})
    return HTTPException(503, detail={"code": "chat_unavailable"})


@router.post("/v1/chat", response_model=ChatResult)
def chat(
    payload: ChatRequest,
    request: Request,
    user_id: UUID = Depends(require_user_id),
    session: Session = Depends(get_session),
    limiter: RateLimiter = Depends(get_limiter),
    context: ToolContext = Depends(get_chat_context),
    model: LLMClient | None = Depends(get_chat_model),
    allow_updates: bool | None = Header(None, alias="X-Allow-Preference-Updates"),
):
    if request.query_params or "x-user-id" in request.headers:
        raise HTTPException(422, detail={"code": "unexpected_chat_input"})
    limiter.check("chat", user_id)
    try:
        safe_text(payload.message)
        if payload.conversation_id is not None:
            with session.begin():
                owned = session.scalar(
                    select(Conversation.id).where(
                        Conversation.id == payload.conversation_id, Conversation.user_id == user_id
                    )
                )
            if owned is None:
                raise AgentError("conversation_unavailable")
        if model is None:
            raise HTTPException(503, detail={"code": "provider_data_not_authorized"})
        if allow_updates is None:
            allow_updates = _WRITE_COMMAND.match(payload.message) is not None
        with conversation_turn(user_id, payload.conversation_id):
            return Agent(model, context).run(
                user_id, payload.message, payload.conversation_id, allow_updates=allow_updates
            )
    except AgentError as exc:
        raise agent_failure(exc) from None
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "chat_unavailable"}) from None
