FROM python:3.12-slim

# Install uv
RUN pip install --no-cache-dir uv

WORKDIR /app

# Copy dependency files and install production deps
COPY pyproject.toml ./
RUN uv sync --no-dev --no-install-project

# Copy application source
COPY . .
RUN uv sync --no-dev

EXPOSE 8000

# Apply migrations then start the server
CMD ["sh", "-c", "uv run alembic upgrade head && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000"]
