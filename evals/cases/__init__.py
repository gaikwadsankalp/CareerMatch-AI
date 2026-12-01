"""Case definitions and an explicit local human-review gate."""

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator

from app.schemas.preferences import Preferences
from app.schemas.search import SearchFilters

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Grade = Annotated[StrictInt, Field(ge=0, le=3)]


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    persona: Text
    query: Text
    preferences: Preferences = Field(default_factory=Preferences)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    expected: Literal["ranking", "empty", "unsupported"] = "ranking"
    status: Literal["unreviewed", "human_reviewed", "synthetic"] = "unreviewed"
    judgments: dict[Text, Grade] = Field(default_factory=dict)

    @model_validator(mode="after")
    def consistent(self):
        if self.status == "unreviewed" and self.judgments:
            raise ValueError("unreviewed cases cannot carry grades")
        if (self.preferences.remote is not None) != (self.expected == "unsupported"):
            raise ValueError("remote constraint and expected outcome disagree")
        if self.expected != "ranking" and any(self.judgments.values()):
            raise ValueError("non-ranking outcomes cannot have relevant jobs")
        return self


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def load_cases(path: Path, dataset):
    cases = []
    seen = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            case = Case.model_validate(json.loads(line, object_pairs_hook=unique_keys))
            expected = {"historical": "unreviewed", "synthetic": "synthetic"}[dataset]
            if case.case_id in seen or case.status != expected:
                raise ValueError("inconsistent case identity or provenance")
        except (ValueError, TypeError):
            raise ValueError(f"invalid case at {path.name} line {line_number}") from None
        seen.add(case.case_id)
        cases.append(case)
    if not cases:
        raise ValueError("empty case file")
    return cases


def read_review(path, case, signature, candidates):
    """Keep reviewer edits on rerun and reject stale or incomplete approvals."""
    header = {
        "case": case.model_dump(mode="json", exclude={"status", "judgments"}),
        "signature": signature,
    }
    expected = {c["source_id"]: c for c in candidates}
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        packet = {
            **header,
            "status": "unreviewed",
            "candidates": [{**c, "grade": None} for c in candidates],
        }
        with path.open("x", encoding="utf-8") as stream:
            json.dump(packet, stream, ensure_ascii=False, indent=2)
        return case
    packet = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    if any(packet.get(k) != v for k, v in header.items()):
        raise ValueError(f"stale review for {case.case_id}")
    rows = packet["candidates"]
    labels = {r["source_id"]: r["grade"] for r in rows}
    if len(rows) != len(labels) or labels.keys() != expected.keys():
        raise ValueError(f"review pool differs for {case.case_id}")
    for row in rows:
        if {k: v for k, v in row.items() if k != "grade"} != expected[row["source_id"]]:
            raise ValueError(f"review metadata differs for {case.case_id}")
        grade = row["grade"]
        if grade is not None and (type(grade) is not int or not 0 <= grade <= 3):
            raise ValueError("review grades must be whole numbers from 0 through 3")
    if packet["status"] == "unreviewed":
        return case
    if packet["status"] != "human_reviewed":
        raise ValueError("invalid review status")
    return Case.model_validate({**header["case"], "status": "human_reviewed", "judgments": labels})
