FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .

# Cloud Run sets PORT. uvicorn must bind 0.0.0.0.
ENV PORT=8080
CMD ["uv", "run", "--no-sync", "python", "app.py"]
