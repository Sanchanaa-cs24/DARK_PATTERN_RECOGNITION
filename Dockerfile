FROM python:3.14-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm ca-certificates libatomic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY . .
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /var/data \
    && chown -R appuser:appuser /app /var/data /ms-playwright
USER appuser

EXPOSE 10000
CMD ["sh", "-c", "gunicorn --workers 1 --threads 8 --timeout 240 --bind 0.0.0.0:${PORT:-10000} app:app"]

