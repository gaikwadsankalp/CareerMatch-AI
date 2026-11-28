from hashlib import shake_256

from app.services.embeddings import unit_vectors


class FakeClient:
    dimension = 384

    def __init__(self, model_id="fake-v1"):
        self.model_id = model_id
        self.inputs = []

    def embed(self, texts):
        self.inputs.extend(texts)
        raw = [
            [n - 128 for n in shake_256((self.model_id + t).encode()).digest(384)] for t in texts
        ]
        return unit_vectors(raw, len(texts))
