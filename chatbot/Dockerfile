FROM python:3.12-slim AS base

WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir uv && uv sync --no-dev

COPY backend/ backend/
COPY frontend/ frontend/
RUN mkdir -p audit workspace

EXPOSE 8000
CMD ["uv", "run", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]
