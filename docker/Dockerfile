# Multi-stage build for DeepTech Outreach Platform
FROM python:3.15-slim as builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends     build-essential     libpq-dev     && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY pyproject.toml requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The content studio draws its video scenes and carousel slides as web pages with
# HyperFrames (Apache-2.0) and GSAP (GreenSock's own no-charge licence), both
# fetched as published packages. Pinned: a scene must not change its look.
FROM node:26-bookworm-slim as motion
WORKDIR /opt/hyperframes
RUN npm init -y >/dev/null \
    && npm install --no-audit --no-fund hyperframes@0.10.28 gsap@3.13.0

# Build the React + TypeScript operator UI served at /app/
FROM node:22-bookworm-slim as frontend-builder
WORKDIR /frontend
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Production stage
FROM python:3.15-slim

WORKDIR /app

# Install runtime dependencies
# ffmpeg (with ffprobe) and the fonts are for the content studio's videos.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    ffmpeg \
    fonts-dejavu-core \
    fonts-inter \
    && rm -rf /var/lib/apt/lists/*

# Copy Python packages from builder
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# The renderer: Node, HyperFrames and a headless Chrome that opens only pages
# the studio wrote itself and our own website.
COPY --from=motion /usr/local/bin/node /usr/local/bin/node
COPY --from=motion /opt/hyperframes /opt/hyperframes
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright HYPERFRAMES_HOME=/opt/hyperframes
RUN playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

# Copy application code (config lives under src/config, not a top-level config/)
# src/ carries the operator interface too (src/dashboard/frontend), which the
# API process serves at /ui -- there is no separate frontend build or image.
COPY src/ ./src/
COPY packages/ ./packages/
COPY apps/ ./apps/
COPY --from=frontend-builder /frontend/dist ./frontend/dist
COPY alembic/ ./alembic/
# alembic.ini lives under src/, not at the repo root. It is copied to the root
# here because `alembic` resolves script_location relative to the config file's
# directory, and the migration scripts are at /app/alembic.
COPY src/alembic.ini ./alembic.ini
COPY pyproject.toml ./pyproject.toml

# Create data/logs dirs owned by appuser (real data is mounted/volumed at runtime)
RUN mkdir -p /app/data /app/logs

# Create non-root user
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# Environment
ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "src.dashboard.backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
