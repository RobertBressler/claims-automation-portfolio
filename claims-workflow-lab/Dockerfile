# Claims Workflow Lab. Default image is the text-only demo (no speech packages, no models).
# Optional speech build:  docker build --build-arg SPEECH=1 .   (adds faster-whisper / Kokoro packages;
# the speech models are downloaded on first start into the /data volume - roughly 0.5 GB, needs internet).
FROM ghcr.io/astral-sh/uv:0.11.15@sha256:e590846f4776907b254ac0f44b5b380347af5d90d668138ca7938d1b0c2f98d3 AS uv
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG SPEECH=0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH" \
    CLAIMS_LAB_DATA_DIR=/data CLAIMS_LAB_MODELS_DIR=/data/models HF_HOME=/data/models/hf CUDA_VISIBLE_DEVICES=""
COPY --from=uv /uv /usr/local/bin/uv
RUN useradd --create-home --uid 10001 app && mkdir -p /data /opt/venv && chown app:app /data /opt/venv
WORKDIR /app
COPY --chown=app:app pyproject.toml uv.lock .python-version README.md LICENSE ./
USER app
RUN if [ "$SPEECH" = "1" ]; then uv sync --frozen --no-dev --no-install-project --extra speech; \
    else uv sync --frozen --no-dev --no-install-project; fi
COPY --chown=app:app src ./src
COPY --chown=app:app config ./config
COPY --chown=app:app fixtures ./fixtures
COPY --chown=app:app schemas ./schemas
COPY --chown=app:app examples ./examples
COPY --chown=app:app scripts/seed_demo.py ./scripts/seed_demo.py
COPY --chown=app:app --chmod=755 docker/entrypoint.sh /entrypoint.sh
RUN if [ "$SPEECH" = "1" ]; then uv sync --frozen --no-dev --extra speech; else uv sync --frozen --no-dev; fi
ENV CLAIMS_LAB_SPEECH=off
VOLUME ["/data"]
EXPOSE 8741
HEALTHCHECK --interval=15s --timeout=3s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8741/api/v1/health', timeout=2)"
ENTRYPOINT ["/entrypoint.sh"]
