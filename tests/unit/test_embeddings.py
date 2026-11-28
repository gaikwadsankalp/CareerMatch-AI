import math
import sys

import pytest

from app.services.embeddings import LocalEmbeddingClient, job_text, unit_vectors
from tests.embedding_fake import FakeClient


def test_input_format():
    assert job_text("  Analyst ", "  Data\nquality ") == "Analyst\n\nData\nquality"
    assert job_text("Analyst", None) == job_text("Analyst", "   ") == "Analyst"


def test_order_and_repeatability():
    fake = FakeClient()
    a, b = fake.embed(["alpha", "beta"])
    assert a != b and fake.embed(["beta", "alpha"]) == [b, a]
    assert len(a) == fake.dimension == 384 and math.isclose(math.hypot(*a), 1)


@pytest.mark.parametrize(
    "vectors", [[], [[1.0]], [[float("nan")] * 384], [[float("inf")] * 384], [[0.0] * 384]]
)
def test_invalid_output(vectors):
    with pytest.raises(ValueError):
        unit_vectors(vectors, 1)


def test_lazy_initialization(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    client = LocalEmbeddingClient()
    assert client.embed([]) == []
    assert "all-MiniLM-L6-v2@" in client.model_id and "title-description-v1" in client.model_id
