import pytest
from pydantic import ValidationError

from app.schemas.preferences import PreferencePatch, Preferences
from app.services.memory import apply_patch


def test_defaults_and_normalization():
    assert Preferences().model_dump() == {
        "roles": [],
        "locations": [],
        "remote": None,
        "min_salary": None,
        "must_have_skills": [],
        "dealbreakers": [],
        "nice_to_have": [],
    }
    value = Preferences(
        roles=[" Backend ", "Backend"],
        locations=["Pune", "pune"],
        remote=False,
        min_salary=125000.25,
        must_have_skills=[" C++ ", "C#", "C++"],
        nice_to_have=[
            {"field": "work_type", "value": " Full-time "},
            {"field": "work_type", "value": "Full-time"},
        ],
    )
    assert value.roles == ["Backend"]
    assert value.locations == ["Pune", "pune"] and value.must_have_skills == ["C++", "C#"]
    assert value.model_dump()["nice_to_have"] == [{"field": "work_type", "value": "Full-time"}]
    assert Preferences.model_validate_json(value.model_dump_json()).model_dump_json() == (
        value.model_dump_json()
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {"extra": "x"},
        {"roles": "Backend"},
        {"locations": ["  "]},
        {"locations": [1]},
        {"remote": "true"},
        {"remote": 1},
        {"min_salary": True},
        {"min_salary": "1200"},
        {"min_salary": -1},
        {"min_salary": 1_000_000_000_001},
        {"min_salary": float("inf")},
        {"min_salary": float("nan")},
        {"must_have_skills": ["a" * 257]},
        {"roles": ["Java"] * 33},
        {"locations": ["A\x00B"]},
        {"dealbreakers": ["full-time"]},
        {"nice_to_have": [{"field": "sql", "value": "x"}]},
        {"dealbreakers": [{"field": "location", "value": "X", "extra": True}]},
        {"roles": None},
        {"nice_to_have": None},
        {"dealbreakers": [{"field": "role"}]},
    ],
)
def test_invalid_fields(invalid):
    for schema in (Preferences, PreferencePatch):
        with pytest.raises(ValidationError):
            schema.model_validate(invalid)


def test_patch_replacements_preservation_and_clears():
    original = Preferences(roles=["Developer"], locations=["Pune"], min_salary=90000, remote=True)
    changes = PreferencePatch(roles=["Engineer"], min_salary=None, remote=False)
    result = apply_patch(original, changes)
    assert result == Preferences(roles=["Engineer"], locations=["Pune"], remote=False)
    assert apply_patch(result, PreferencePatch(roles=[], remote=None)) == Preferences(
        locations=["Pune"]
    )
    result.locations.append("London")
    assert original == Preferences(
        roles=["Developer"], locations=["Pune"], min_salary=90000, remote=True
    )


@pytest.mark.parametrize(
    ("field", "positive"),
    [
        ("skill", {"must_have_skills": ["C#"]}),
        ("role", {"roles": ["C#"]}),
        ("location", {"locations": ["C#"]}),
        ("seniority", {"nice_to_have": [{"field": "seniority", "value": "C#"}]}),
    ],
)
def test_direct_conflicts_validate_entire_snapshot(field, positive):
    excluded = {"field": field, "value": "C#"}
    with pytest.raises(ValidationError, match="conflict"):
        Preferences(**positive, dealbreakers=[excluded])
    with pytest.raises(ValidationError, match="conflict"):
        apply_patch(Preferences(**positive), PreferencePatch(dealbreakers=[excluded]))
    assert (
        apply_patch(Preferences(**positive), PreferencePatch()).model_dump()["dealbreakers"] == []
    )
