import pytest
from pydantic import ValidationError

from app.schemas.preferences import Preferences
from app.schemas.search import EvidenceQuote, SearchResult
from app.services.ranking import (
    WEIGHTS,
    RankingWeights,
    UnsupportedRemote,
    hard_conditions,
    rank_candidates,
    select_evidence,
    validate_evidence,
)


def job(id=1, score=1 / 61, **fields):
    defaults = dict(
        id=id,
        source_id=str(id),
        title="Engineer",
        company=None,
        location="Pune",
        work_type=None,
        seniority=None,
        skills=["C++"],
        salary_min=None,
        salary_max=None,
        score=score,
        lexical_rank=1,
        semantic_rank=None,
    )
    return SearchResult(**(defaults | fields))


def test_weighted_scores_and_limits():
    assert list(WEIGHTS.model_dump().values()) == [0.60, 0.15, 0.10, 0.15]
    for bad in ({"hybrid": 0}, {"role": -1}, {"location": 0.99}, {"hybrid": float("nan")}):
        with pytest.raises(ValidationError):
            RankingWeights(**bad)
    prefs = Preferences(
        roles=["Engineer"],
        locations=["pune"],
        nice_to_have=[
            {"field": "skill", "value": "C++"},
            {"field": "work_type", "value": "Contract"},
        ],
    )
    (result,) = rank_candidates([job()], {}, "engineer", prefs, 4, 1)
    assert result.contributions.model_dump() == pytest.approx(
        {"hybrid": 0.3, "role": 0.15, "location": 0, "nice_to_have": 0.075}
    )
    assert result.personalized_score == pytest.approx(0.525)
    assert result.preference_version == 4 and result.rank == 1
    for soft, score in [(Preferences(), 0.5), (Preferences(roles=["Engineer"]), 0.45 / 0.75)]:
        rows = rank_candidates([job(10), job(2)], {}, "Engineer", soft, 0, 2)
        assert [r.id for r in rows] == [10, 2]
        assert rows[0].personalized_score == pytest.approx(score)
        assert rows[0].contributions.location is None
    jobs = [job(i) for i in range(51)]
    with pytest.raises(ValueError):
        rank_candidates(jobs, {}, "q", prefs, 1, 10)


def test_quote_validation_and_provisional_reason():
    title, description = "Platform Engineer", "We maintain Python APIs.\nOther duties."
    quote = EvidenceQuote(source="description", quote="Python APIs")
    assert validate_evidence(quote, title, description)
    for other in ("Python APIs!", "PYTHON APIs", "a different posting"):
        assert not validate_evidence(
            EvidenceQuote(source="description", quote=other), title, description
        )
    assert not validate_evidence(
        EvidenceQuote(source="title", quote="Python APIs"), title, description
    )
    for bad in ("", "   ", "x" * 161):
        with pytest.raises(ValidationError):
            EvidenceQuote(source="title", quote=bad)
    picked = select_evidence(title, description, "Python", Preferences())
    assert picked and picked.source == "description" and "Python" in picked.quote
    assert validate_evidence(picked, title, description)
    assert select_evidence(" ", None, "Python", Preferences()) is None
    (result,) = rank_candidates([job(title=title)], {1: description}, "Python", Preferences(), 1, 1)
    assert result.reason == f"The posting’s description includes “{result.evidence[0].quote}”."
    assert result.evidence == [picked]
    assert not validate_evidence(quote, "Other job", "We build Java services.")
    long_line = "x" * 240 + "Python" + "y" * 240
    excerpt = select_evidence(title, long_line, "Python", Preferences())
    assert "Python" in excerpt.quote and len(excerpt.quote) <= 160
    assert validate_evidence(excerpt, title, long_line)


def test_rerank_all_fifty_before_final_limit():
    rows = [job(i, score=2 / 61, location=None) for i in range(49)]
    rows.append(job(49, score=2 / 61))
    prefs = Preferences(
        roles=["Engineer"], locations=["Pune"], nice_to_have=[{"field": "skill", "value": "C++"}]
    )
    (winner,) = rank_candidates(rows, {}, "Engineer", prefs, 0, 1)
    assert winner.id == 49 and winner.personalized_score == pytest.approx(1)
    ordinary = rank_candidates(rows, {}, "Engineer", Preferences(), 0, 50)
    assert [r.id for r in ordinary] == list(range(50))


@pytest.mark.parametrize("remote", [True, False])
def test_unsupported_remote(remote):
    with pytest.raises(UnsupportedRemote):
        hard_conditions(Preferences(remote=remote))
