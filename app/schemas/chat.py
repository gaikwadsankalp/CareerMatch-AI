from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.search import Recommendation


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID | None = None
    message: str = Field(strict=True, min_length=1, max_length=3000, repr=False)

    @field_validator("message")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("message must contain text")
        return value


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
