# Minimal static landing page for the portfolio (Python's built-in HTTP server, no extra packages).
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
RUN useradd --create-home --uid 10001 app
WORKDIR /srv
COPY --chown=app:app site/ ./
USER app
EXPOSE 8700
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8700/', timeout=2)"
CMD ["python", "-m", "http.server", "8700", "--bind", "0.0.0.0", "--directory", "/srv"]
