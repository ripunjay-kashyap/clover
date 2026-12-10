# Clover API container, for Google Cloud Run (or any container host).
#   docker build -t clover-api .  &&  docker run --rm -p 8080:8080 --env-file .env clover-api
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

COPY clover ./clover
COPY data ./data

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8080
# Cloud Run sets PORT. --proxy-headers takes the visitor's address from Google's front end, for rate limits.
CMD ["sh", "-c", "exec uvicorn clover.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
