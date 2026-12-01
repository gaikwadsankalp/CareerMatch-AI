FROM python:3.12-slim
WORKDIR /workspace
COPY pyproject.toml alembic.ini ./
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1+cpu" \
    && python -m pip install --no-cache-dir ".[dev,embeddings]"
COPY app/ app/
RUN python -m pip install --no-cache-dir --no-deps .
COPY tests/ tests/
COPY scripts/ scripts/
COPY evals/ evals/
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--no-proxy-headers", "--no-access-log", "--host", "0.0.0.0", "--port", "8000"]
