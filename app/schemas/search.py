from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

MAX_RESULTS = 50
DEFAULT_LIMIT = 10
Label = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=256, pattern=r"^[^\x00]*$"),
]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location: Label | None = None
    work_type: Label | None = None
    seniority: Label | None = None
    salary_min: Money | None = None
    salary_max: Money | None = None
    required_skills: list[Label] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def check_salary_range(self):
        if self.salary_min is not None and self.salary_max is not None:
            if self.salary_min > self.salary_max:
                raise ValueError("salary_min exceeds salary_max")
        return self


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$"
        ),
    ]
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_RESULTS, strict=True)
    use_preferences: bool = Field(default=False, strict=True)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    record_matches: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_recording(self):
        if self.record_matches and not self.use_preferences:
            raise ValueError("record_matches requires personalized search")
        return self


class SearchResult(BaseModel):
    id: int
    source_id: str
    title: str
    company: str | None
    location: str | None
    work_type: str | None
    seniority: str | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    skills: list[str] | None
    score: float
    lexical_rank: int | None
    semantic_rank: int | None


class SearchResponse(BaseModel):
    results: list[SearchResult]


MAX_QUOTE_LENGTH = 160
UnitScore = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class EvidenceQuote(BaseModel):
    source: Literal["title", "description"]
    quote: str = Field(min_length=1, max_length=MAX_QUOTE_LENGTH)

    @field_validator("quote")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("blank evidence")
        return value


class FeatureContributions(BaseModel):
    hybrid: UnitScore
    role: UnitScore | None
    location: UnitScore | None
    nice_to_have: UnitScore | None


class Recommendation(SearchResult):
    match_event_id: int | None = None
    personalized_score: UnitScore
    contributions: FeatureContributions
    rank: int = Field(ge=1, le=MAX_RESULTS)
    preference_version: int = Field(ge=0)
    reason: str
    evidence: list[EvidenceQuote]

    @model_serializer(mode="wrap")
    def omit_unrecorded_event(self, handler):
        result = handler(self)
        if self.match_event_id is None:
            result.pop("match_event_id", None)
        return result


class PersonalizedResponse(BaseModel):
    preference_version: int = Field(ge=0)
    results: list[Recommendation]
