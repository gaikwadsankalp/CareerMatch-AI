from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.search import Recommendation


class DraftMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int = Field(gt=0)
    source: Literal["title", "description"]
    quote: str = Field(min_length=1, max_length=160)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reply: Literal[
        "results", "empty", "updated", "details", "unsupported_remote", "tool_error", "help"
    ]
    matches: list[DraftMatch] = Field(max_length=5)


class ChatResult(BaseModel):
    conversation_id: UUID
    reply: str
    matches: list[Recommendation]
    preferences_version: int
