"""Provider-neutral model transport contract and deterministic scripted implementation."""

from collections import deque
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class AgentError(Exception):
    """A safe error code. Never include transport responses or raw SQL in this exception."""


class RateLimited(AgentError):
    def __init__(self, delay: float):
        super().__init__("rate_limited")
        self.delay = delay


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    arguments: str = Field(max_length=8192)


class ModelTurn(BaseModel):
    text: str = Field(default="", max_length=12000)
    calls: list[ToolRequest] = Field(default_factory=list, max_length=16)
    stop: Literal["stop", "tools", "finalize"]
    usage: dict[str, int] | None = None


@dataclass
class ModelRequest:
    messages: list[dict]
    tools: dict[str, dict]
    final_schema: dict
    timeout: float
    max_output: int
    deadline: float | None = None


class LLMClient(Protocol):
    def complete(self, request: ModelRequest) -> ModelTurn: ...


class FakeLLM:
    def __init__(
        self, script: Iterable[ModelTurn | AgentError | Callable[[ModelRequest], ModelTurn]]
    ):
        self.script = deque(script)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelTurn:
        self.requests.append(deepcopy(request))
        if not self.script:
            raise AgentError("fake_exhausted")
        item = self.script.popleft()
        if isinstance(item, AgentError):
            raise item
        return item(request) if callable(item) else item
