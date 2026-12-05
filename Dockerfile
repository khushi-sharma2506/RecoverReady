# RecoverReady: simulation-only service. Not built or run on the authoring machine (no Docker there).
# Base pinned to a minor tag; for fully immutable builds pin by digest: python:3.12-slim@sha256:<digest>.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/code \
    APP_DATA_DIR=/app/data/data \
    APP_SANDBOX_TMP_DIR=/tmp \
    RECOVERREADY_DB_PATH=/var/lib/recoverready/recoverready.db \
    APP_PORT=8080 \
    SIMULATION_ONLY=true

WORKDIR /app

# Dependencies first (cached layer). Constraints file pins the exact tested versions.
COPY code/requirements.txt /app/code/requirements.txt
COPY scripts/requirements.lock.txt /app/scripts/requirements.lock.txt
RUN pip install -r /app/code/requirements.txt -c /app/scripts/requirements.lock.txt \
    && useradd --no-create-home --shell /usr/sbin/nologin --uid 10001 appuser

# The UI is static HTML/CSS/ES modules under code/src/ui: no Node build stage needed.
COPY code /app/code
COPY docs /app/docs
# Synthetic organiser data only; extracted at build time from the zip shipped in the repo.
RUN python -m zipfile -e "/app/docs/Data and FAQs/data.zip" "/app/docs/Data and FAQs" \
    && mkdir -p /app/data /var/lib/recoverready \
    && ln -s "/app/docs/Data and FAQs/data" /app/data/data \
    && chown -R appuser:appuser /var/lib/recoverready

# Code and data stay root-owned (read-only to the app); only the DB volume is writable.
USER appuser
VOLUME ["/var/lib/recoverready"]

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)" || exit 1
# No --reload. Behind a reverse proxy add --proxy-headers.
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8080"]
