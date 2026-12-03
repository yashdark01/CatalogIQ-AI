FROM python:3.12-slim

# Install uv
RUN pip install --no-cache-dir uv && useradd --create-home --shell /bin/bash appuser

WORKDIR /app

# Copy dependency files and install production deps
COPY pyproject.toml ./
RUN uv sync --no-dev --no-install-project

# Copy application source
COPY . .
RUN uv sync --no-dev && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Migrations run in a dedicated release/migrate step before API & worker rollout
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
