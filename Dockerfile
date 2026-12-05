FROM node:20-slim AS ui-builder

WORKDIR /ui
COPY code/src/ui/package.json code/src/ui/package-lock.json /ui/
RUN npm ci
COPY code/src/ui /ui
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/code \
    APP_DATA_DIR=/app/data/data \
    APP_SANDBOX_TMP_DIR=/tmp \
    SIMULATION_ONLY=true

WORKDIR /app
COPY code/requirements.txt /app/code/requirements.txt
RUN pip install --no-cache-dir -r /app/code/requirements.txt \
    && useradd --create-home --uid 10001 appuser

COPY code /app/code
COPY --from=ui-builder /ui/dist /app/code/src/ui/dist
COPY docs /app/docs
RUN python -m zipfile -e "/app/docs/Data and FAQs/data.zip" "/app/docs/Data and FAQs" \
    && mkdir -p /app/data && ln -s "/app/docs/Data and FAQs/data" /app/data/data \
    && chown -R appuser:appuser /app/code /app/data
USER appuser

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)" || exit 1
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8080"]
