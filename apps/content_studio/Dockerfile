# Dedicated standalone Content Studio microservice Dockerfile
# Carries Node 26 + HyperFrames + GSAP + ffmpeg + headless Chromium independently
# from the Core API / Email Campaigns image.
FROM python:3.11-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

FROM node:26-bookworm-slim AS motion
WORKDIR /opt/hyperframes
RUN npm init -y >/dev/null \
    && npm install --no-audit --no-fund hyperframes@0.10.28 gsap@3.13.0

FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    ffmpeg \
    fonts-dejavu-core \
    fonts-inter \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=motion /usr/local/bin/node /usr/local/bin/node
COPY --from=motion /opt/hyperframes /opt/hyperframes

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright HYPERFRAMES_HOME=/opt/hyperframes
RUN playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY src/ ./src/
COPY packages/ ./packages/
COPY apps/content_studio/ ./apps/content_studio/
COPY pyproject.toml ./pyproject.toml

RUN mkdir -p /app/data /app/logs \
    && useradd -m -u 1000 appuser \
    && chown -R appuser:appuser /app
USER appuser

ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

EXPOSE 8200

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8200/livez || exit 1

CMD ["uvicorn", "apps.content_studio.main:app", "--host", "0.0.0.0", "--port", "8200", "--no-server-header"]
