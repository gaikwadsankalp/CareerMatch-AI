"""Local sentence embeddings for active, versioned job content."""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Protocol

from sqlalchemy import func, or_, select, update
from sqlalchemy.engine import Engine

from app.db.models import Job

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
DIMENSION = 384


class EmbeddingClient(Protocol):
    model_id: str
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def job_text(title: str, description: str | None) -> str:
    return "\n\n".join(part.strip() for part in (title, description or "") if part.strip())


def unit_vectors(vectors, expected: int) -> list[list[float]]:
    if len(vectors) != expected:
        raise ValueError("embedding count differs from input count")
    result = []
    for vector in vectors:
        if len(vector) != DIMENSION:
            raise ValueError("expected 384 coordinates")
        values = [float(x) for x in vector]
        norm = math.hypot(*values)
        if not math.isfinite(norm) or norm == 0:
            raise ValueError("expected a finite nonzero vector")
        result.append([x / norm for x in values])
    return result


class EmbeddingUnavailable(Exception):
    """Query embedding could not be computed or validated."""


class ModelLoadError(RuntimeError):
    pass


class LocalEmbeddingClient:
    model_id = f"{MODEL}@{REVISION}:title-description-v1"
    dimension = DIMENSION

    def __init__(self):
        self._model = None
        self.cache_seconds = 0.0
        self.load_seconds = 0.0
        self.inference_seconds = 0.0

    def load(self):
        if self._model is not None:
            return self._model
        try:
            from huggingface_hub import snapshot_download

            start = perf_counter()
            directory = snapshot_download(
                MODEL,
                revision=REVISION,
                allow_patterns=[
                    "config.json",
                    "config_sentence_transformers.json",
                    "model.safetensors",
                    "modules.json",
                    "sentence_bert_config.json",
                    "1_Pooling/config.json",
                    "tokenizer.json",
                    "tokenizer_config.json",
                    "special_tokens_map.json",
                    "vocab.txt",
                ],
            )
            self.cache_seconds = perf_counter() - start
            start = perf_counter()
            from sentence_transformers import SentenceTransformer

            model = SentenceTransformer(
                directory,
                device="cpu",
                local_files_only=True,
                model_kwargs={"use_safetensors": True},
            )
            if model.get_sentence_embedding_dimension() != DIMENSION:
                raise ValueError("unexpected model dimension")
            self._model = model
            self.load_seconds = perf_counter() - start
        except Exception as exc:
            raise ModelLoadError(
                "Check the CPU embeddings dependencies, access to huggingface.co, "
                "and the pinned snapshot in the writable HF_HOME cache."
            ) from exc
        return self._model

    def embed(self, texts):
        if not texts:
            return []
        model = self.load()
        start = perf_counter()
        vectors = model.encode(
            list(texts), batch_size=len(texts), normalize_embeddings=True, show_progress_bar=False
        )
        self.inference_seconds += perf_counter() - start
        return unit_vectors(vectors, len(texts))


@dataclass
class EmbeddingStats:
    eligible: int = 0
    embedded: int = 0
    deferred: int = 0
    failed: int = 0
    failed_batches: int = 0
    error: str | None = None


def embed_jobs(
    engine: Engine,
    client: EmbeddingClient,
    *,
    batch_size: int = 32,
    limit: int | None = None,
    progress: Callable[[EmbeddingStats], None] | None = None,
) -> EmbeddingStats:
    if batch_size < 1 or (limit is not None and limit < 1):
        raise ValueError("batch size and job limit must be positive")
    if client.dimension != DIMENSION or not client.model_id:
        raise ValueError("expected a named 384-dimensional embedding client")
    table = Job.__table__
    pending = or_(
        Job.embedding.is_(None),
        Job.embedded_hash.is_(None),
        Job.embedded_hash.is_distinct_from(Job.content_hash),
        Job.embedding_model.is_distinct_from(client.model_id),
    )
    with engine.connect() as conn:
        total, missing_hash, ceiling = conn.execute(
            select(
                func.count(), func.count().filter(Job.content_hash.is_(None)), func.max(Job.id)
            ).where(Job.is_active, pending)
        ).one()
    stats = EmbeddingStats(eligible=total, deferred=missing_hash)
    remaining = total - missing_hash if limit is None else min(limit, total - missing_hash)
    cursor = None
    while remaining:
        query = select(
            Job.id, Job.title, Job.description, Job.content_hash, Job.embedding_model
        ).where(Job.is_active, pending, Job.content_hash.is_not(None), Job.id <= ceiling)
        if cursor is not None:
            query = query.where(Job.id > cursor)
        with engine.connect() as conn:
            rows = conn.execute(query.order_by(Job.id).limit(min(batch_size, remaining))).all()
        if not rows:
            break
        cursor = rows[-1].id
        remaining -= len(rows)
        try:
            texts = [job_text(row.title, row.description) for row in rows]
            vectors = unit_vectors(client.embed(texts), len(rows))
            saved = 0
            with engine.begin() as conn:
                for row, vector in zip(rows, vectors, strict=True):
                    saved += conn.execute(
                        update(table)
                        .where(
                            Job.id == row.id,
                            Job.is_active,
                            Job.content_hash == row.content_hash,
                            Job.embedding_model.is_not_distinct_from(row.embedding_model),
                            pending,
                        )
                        .values(
                            embedding=vector,
                            embedded_hash=row.content_hash,
                            embedding_model=client.model_id,
                        )
                    ).rowcount
        except Exception as exc:
            stats.failed = len(rows)
            stats.failed_batches = 1
            stats.error = str(exc) if isinstance(exc, ModelLoadError) else type(exc).__name__
            if progress:
                progress(stats)
            break
        stats.embedded += saved
        stats.deferred += len(rows) - saved
        if progress:
            progress(stats)
    return stats
