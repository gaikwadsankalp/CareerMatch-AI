FROM python:3.12-slim
WORKDIR /workspace
COPY pyproject.toml alembic.ini ./
COPY app/ app/
RUN python -m pip install --no-cache-dir ".[dev]"
COPY tests/ tests/
COPY scripts/ scripts/
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
