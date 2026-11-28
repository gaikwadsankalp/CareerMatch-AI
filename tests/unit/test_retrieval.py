import pytest
from pydantic import ValidationError

from app.schemas.search import SearchRequest
from app.services.retrieval import CANDIDATE_DEPTH, reciprocal_rank_fusion


def test_rrf():
    ranks = reciprocal_rank_fusion([5, 5, 3], [1, 2, 5])
    assert ranks == [(5, 1 / 61 + 1 / 63), (1, 1 / 61), (2, 1 / 62), (3, 1 / 62)]
    assert reciprocal_rank_fusion([], []) == []
    assert reciprocal_rank_fusion([], [9]) == reciprocal_rank_fusion([9], []) == [(9, 1 / 61)]
    assert reciprocal_rank_fusion([4], [2]) == [(2, 1 / 61), (4, 1 / 61)]
    assert CANDIDATE_DEPTH == 50


@pytest.mark.parametrize(
    "body",
    [
        {"query": "  "},
        {"query": "a" * 1001},
        {"limit": 0},
        {"limit": 51},
        {"filters": {"salary_min": 100, "salary_max": 50}},
        {"filters": {"remote": True}},
        {"filters": {"required_skills": [" "]}},
        {"filters": {"location": "x\x00y"}},
    ],
)
def test_schema_validation(body):
    with pytest.raises(ValidationError):
        SearchRequest.model_validate({"query": "Java", **body})
