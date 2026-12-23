# Multi-stage build for DeepTech Outreach Platform
FROM python:3.11-slim as builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends     build-essential     libpq-dev     && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY pyproject.toml requirements.txt ./
# CPU-only torch first: the default PyPI Linux wheel bundles several GB of
# unused NVIDIA/CUDA libraries (no GPU exists anywhere in this deployment),
# which bloats the image and burns disk/build time for nothing.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

# Production stage
FROM python:3.11-slim

WORKDIR /app

# Install runtime dependencies
# NOTE: Playwright is declared as a Python dependency but is not actually
# used anywhere in src/ today. We deliberately do NOT install its Chromium
# browser here (playwright install chromium) to keep the image small and
# memory usage low on a cost-constrained single EC2 host. If a spider
# starts driving a real browser, add:
#   RUN playwright install --with-deps chromium
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Copy Python packages from builder
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy application code (config lives under src/config, not a top-level config/)
# src/ carries the operator interface too (src/dashboard/frontend), which the
# API process serves at /ui -- there is no separate frontend build or image.
COPY src/ ./src/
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

CMD ["uvicorn", "src.dashboard.backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
