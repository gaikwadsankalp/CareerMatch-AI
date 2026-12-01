import json
import math

import pytest
from pydantic import ValidationError

from evals.cases import Case, load_cases, read_review
from evals.metrics import at_k


def test_graded_metrics_duplicates_and_cutoffs():
    labels = {"a": 3, "b": 2, "c": 1, "d": 0}
    ranking = ["b", "b", "unjudged", "d", "c", "a"]
    ideal = 7 + 3 / math.log2(3) + 0.5
    recall, ndcg = at_k(ranking, labels, 5)
    assert recall == pytest.approx(2 / 3)
    assert ndcg == pytest.approx((3 + 1 / math.log2(6)) / ideal)
    assert at_k(ranking, labels, 10) == pytest.approx(
        (1, (3 + 1 / math.log2(6) + 7 / math.log2(7)) / ideal)
    )
    assert at_k([], labels, 5) == (0, 0)
    assert at_k(["a"], {"a": 2}, 10) == (1, 1)
    assert at_k(["a"], {"a": 0}, 5) is None
    assert at_k([], {}, 10) is None


@pytest.mark.parametrize("labels", [{"a": -1}, {"a": 4}, {"a": True}, {"a": "3"}, {"": 2}])
def test_malformed_judgments(labels):
    with pytest.raises(ValueError):
        at_k([], labels, 5)


def test_review_gate(tmp_path):
    case = Case(case_id="example", persona="Engineer", query="Java")
    with pytest.raises(ValidationError):
        Case.model_validate({**case.model_dump(), "judgments": {"a": 3}})
    candidates = [{"source_id": "a", "title": "Fictional job"}]
    path = tmp_path / "example.json"
    assert read_review(path, case, "signature", candidates).status == "unreviewed"
    packet = json.loads(path.read_text())
    packet["status"] = "human_reviewed"
    path.write_text(json.dumps(packet))
    with pytest.raises(ValueError):
        read_review(path, case, "signature", candidates)
    packet["candidates"][0]["grade"] = 0
    path.write_text(json.dumps(packet))
    assert read_review(path, case, "signature", candidates).judgments == {"a": 0}
    with pytest.raises(ValueError):
        read_review(path, case, "different", candidates)
    assert json.loads(path.read_text()) == packet
    packet["candidates"][0]["title"] = "Edited title"
    path.write_text(json.dumps(packet))
    with pytest.raises(ValueError, match="metadata differs"):
        read_review(path, case, "signature", candidates)


def test_reject_duplicate_case_ids_and_keys(tmp_path):
    path = tmp_path / "cases.jsonl"
    row = '{"case_id":"x","persona":"Engineer","query":"Java"}'
    for content in (row + "\n" + row, row.replace('"query":"Java"', '"query":"QA","query":"Java"')):
        path.write_text(content)
        with pytest.raises(ValueError):
            load_cases(path, "historical")
