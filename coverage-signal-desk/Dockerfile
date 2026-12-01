# Coverage Signal Desk - standard library only; no third-party runtime packages.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 app && mkdir -p /data/report /data/demo && chown -R app:app /data
WORKDIR /app
COPY --chown=app:app coverage_desk ./coverage_desk
COPY --chown=app:app config ./config
COPY --chown=app:app data ./data
COPY --chown=app:app --chmod=755 docker/entrypoint.sh /entrypoint.sh
USER app
VOLUME ["/data"]
EXPOSE 8701
HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8701/health', timeout=2)"
ENTRYPOINT ["/entrypoint.sh"]
