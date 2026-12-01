"""Macro-averaged ranking metrics over stable source IDs."""

from math import fsum, log2
from statistics import mean


def validate_grades(judgments):
    if not isinstance(judgments, dict) or any(
        not isinstance(key, str) or not key.strip() or type(grade) is not int or not 0 <= grade <= 3
        for key, grade in judgments.items()
    ):
        raise ValueError("judgments require nonblank source IDs and integer grades 0–3")


def at_k(ranking, judgments, k):
    validate_grades(judgments)
    if type(k) is not int or k < 1:
        raise ValueError("k must be a positive integer")
    positives = sum(grade > 0 for grade in judgments.values())
    if not positives:
        return None
    seen = set()
    gains = []
    hits = 0
    for rank, key in enumerate(ranking[:k], 1):
        grade = 0 if key in seen else judgments.get(key, 0)
        seen.add(key)
        hits += grade > 0
        gains.append((2**grade - 1) / log2(rank + 1))
    ideal = fsum(
        (2**grade - 1) / log2(rank + 1)
        for rank, grade in enumerate(sorted(judgments.values(), reverse=True)[:k], 1)
    )
    return hits / positives, fsum(gains) / ideal


def scores(order, judgments):
    result = {}
    for k in (5, 10):
        pair = at_k(order, judgments, k)
        if pair is None:
            return None
        result[f"Recall@{k}"], result[f"nDCG@{k}"] = pair
    return result


def macro(values):
    rows = list(values)
    return {key: mean(row[key] for row in rows) for key in rows[0]} if rows else None
