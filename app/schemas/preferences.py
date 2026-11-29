"""Typed snapshots and partial updates for persistent job preferences."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.schemas.search import Label


class PreferenceTerm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    field: Literal["role", "location", "skill", "work_type", "seniority"]
    value: Label


def _unique[T](items: list[T]) -> list[T]:
    return list(dict.fromkeys(items))


Labels = Annotated[list[Label], Field(max_length=32), AfterValidator(_unique)]
Terms = Annotated[list[PreferenceTerm], Field(max_length=32), AfterValidator(_unique)]
AnnualUSD = Annotated[
    float, Field(ge=0, le=1_000_000_000_000, description="Minimum annual salary in USD")
]


class PreferencePatch(BaseModel):
    """Only explicitly supplied fields participate in a patch."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    roles: Labels = Field(default_factory=list)
    locations: Labels = Field(default_factory=list)
    remote: bool | None = None
    min_salary: AnnualUSD | None = None
    must_have_skills: Labels = Field(default_factory=list)
    dealbreakers: Terms = Field(default_factory=list)
    nice_to_have: Terms = Field(default_factory=list)


class Preferences(PreferencePatch):
    @model_validator(mode="after")
    def check_conflicts(self):
        desired = {(term.field, term.value) for term in self.nice_to_have}
        for field, labels in (
            ("role", self.roles),
            ("location", self.locations),
            ("skill", self.must_have_skills),
        ):
            desired.update((field, label) for label in labels)
        for term in self.dealbreakers:
            if (term.field, term.value) in desired:
                raise ValueError(f"preference conflict with a {term.field} dealbreaker")
        return self


class PreferenceSnapshot(BaseModel):
    version: int = Field(ge=0)
    preferences: Preferences
