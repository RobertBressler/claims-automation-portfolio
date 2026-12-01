# Claims Intelligence Gateway. Mock mode by default (no model, no credentials).
# Hosted model: pass CIG_* variables at run time (see .env.example); local model on the Docker host:
# CIG_LLM_BASE_URL=http://host.docker.internal:18080/v1 (Compose adds the host-gateway mapping).
FROM ghcr.io/astral-sh/uv:0.11.15@sha256:e590846f4776907b254ac0f44b5b380347af5d90d668138ca7938d1b0c2f98d3 AS uv
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH" \
    CIG_DATA_DIR=/data CIG_BIND_HOST=0.0.0.0 CIG_CLAIMS_API_BASE=http://127.0.0.1:8765/sim
COPY --from=uv /uv /usr/local/bin/uv
RUN useradd --create-home --uid 10001 app && mkdir -p /data /opt/venv && chown app:app /data /opt/venv
WORKDIR /app
COPY --chown=app:app pyproject.toml uv.lock .python-version README.md LICENSE ./
USER app
RUN uv sync --frozen --no-dev --no-install-project --extra anthropic
COPY --chown=app:app src ./src
COPY --chown=app:app data ./data
RUN uv sync --frozen --no-dev --extra anthropic
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/', timeout=2)"
CMD ["python", "-m", "cig.web.app"]
