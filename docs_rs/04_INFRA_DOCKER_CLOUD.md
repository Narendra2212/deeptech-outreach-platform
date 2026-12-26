# Infrastructure, Containerization, Cloud & CI/CD Audit

Your assessment that **containerization and cloud are the strongest parts of this repository** is accurate. Below is the exact topology, what is genuinely well-engineered, and **8 concrete bugs/mismatches** to fix before scaling or refactoring.

---

## 1. Docker & Runtime Topology

The platform uses a **single multi-stage Docker image** reused across `api`, `worker`, `scheduler`, and `flower` (with the vanilla UI served statically from `api`).

- **`docker/Dockerfile`:**
  - `builder` (`python:3.11-slim`): builds Python deps from `requirements.txt`.
  - `motion` (`node:22-bookworm-slim`): installs pinned `hyperframes@0.10.28` + `gsap@3.13.0` into `/opt/hyperframes` (needed only by `content_studio`).
  - Final (`python:3.11-slim`): installs `libpq5`, `curl`, `ffmpeg`, `fonts-dejavu-core`, `fonts-inter`, Node 22 + `/opt/hyperframes`, and headless Playwright Chromium (`--only-shell`). Runs as non-root `appuser` (uid 1000).
  - Default CMD: `uvicorn src.dashboard.backend.main:app --host 0.0.0.0 --port 8000` (1 worker).
- **Dev (`docker/docker-compose.yml`):** 6 containers — `api` (`8090:8000`), `worker` (`-c 4`), `scheduler` (Celery Beat), `db` (`postgres:15-alpine`, `5434:5432`), `redis` (`redis:7-alpine`, `6380:6379`), `flower` (`5557:5555`).
- **Prod (`docker/docker-compose.prod.yml`):** Sized for a single **`t3.medium` (4 GiB RAM)** — limits sum to ~3.58 GiB:
  - `api` (768M), `worker` (1536M, `-c 2`), `scheduler` (256M), `db` (512M, internal only), `redis` (256M, `allkeys-lru` 200MB, internal only), `flower` (128M, `127.0.0.1:5555` only), optional `caddy` (`caddy:2.10.2-alpine`, 128M, `profiles: ["https"]`, ports 80/443).
  - Per-service healthcheck overrides (`celery inspect ping`, `/proc/1/cmdline`, `:5555/healthcheck`, `:2019/config/`).
- **Reverse Proxy (`docker/Caddyfile`):** Auto-TLS for `{$APP_DOMAIN}`, HSTS (`max-age=31536000`), gzip, `25MB` max body, no access logs (intentionally omitted because data-room/unsubscribe URLs carry secrets).
- **ERPNext (`docker/docker-compose.erp.yml`):** Separate 10-container Compose stack (`frappe/erpnext:v16.64.0`, MariaDB 11.8, Redis, etc.) exposed on `127.0.0.1:8080` to keep GPL-3.0 isolated over REST. Needs ~4 GB RAM of its own and **cannot** run on the `t3.medium`.

---

## 2. AWS Cloud Architecture (`infra/aws/`)

Cost-optimized single-EC2 setup (~$35–40/month):
- **Terraform (`ec2.tf`, `ecr.tf`, `network.tf`, `iam_*.tf`, `secrets.tf`):**
  - AL2023 `t3.medium`, 30 GB encrypted `gp3`, Elastic IP, termination protection, `ignore_changes = [ami]`.
  - Security Group is **closed inbound by default** (no SSH, no 80/443 unless opted in); access is via **AWS SSM Session Manager**.
  - ECR repo with `IMMUTABLE` tags + `scan_on_push = true`.
  - Two AWS Secrets Manager secrets (`db` and `app`) with Terraform-generated passwords + 32-byte Fernet `secret_encryption_key`.
  - Least-privilege instance IAM role + **GitHub OIDC deploy role** (no long-lived AWS keys, restricted to `refs/heads/main` and `environment:production`).
- **CloudFormation Add-on (`https-and-backups.yaml`) & Host Scripts (`install.sh`, `templates/backup.sh`, `templates/deploy.sh`):**
  - Separate stack so toggling HTTPS/backups cannot recreate/restart EC2.
  - Encrypted, versioned, public-blocked S3 backup bucket (`DeletionPolicy: Retain`, 35d daily / 400d monthly) with **write-only** IAM permissions (`PutObject`, `AbortMultipartUpload`) on the instance role—a compromised host cannot read or delete backups.
  - AWS DLM nightly EBS snapshots (7 retained).
  - `backup.sh`: `flock` locking, free-space check, `pg_dump -Fc`, **automated restore verification** into a scratch `backup_check` DB (checking Alembic revision + table/index/constraint counts) before uploading to S3, plus `/app/data/backup-status.json` for in-app staleness alerts.
  - `deploy.sh`: fetches secrets into `0600` `.env`, preserves last healthy image as `:previous` (`./deploy.sh rollback`), runs pre-deploy local backup, waits up to 300s via `docker compose up -d --wait` + `/health`.

---

## 3. CI/CD Pipeline (`.github/workflows/ci.yml`)

Three sequential jobs (`test` → `build` → `deploy` on `main`):
- **`test`:** Postgres 15 + Redis 7 services; hard gates for `black`, `isort`, `ruff`, `scripts/generate_reference.py --check`, `scripts/verify_migrations.py` (tests empty DB, legacy adoption, concurrent startup, downgrade/upgrade), `bandit -lll`, `pip-audit`, and `pytest --cov=src`. (`mypy src` runs with `continue-on-error: true` due to 271 pre-existing type errors.)
- **`build`:** Builds `docker/Dockerfile`, smoke-tests `import src`, pushes immutable `${{ github.sha }}` image to ECR via OIDC.
- **`deploy`:** Triggers `/opt/deeptech-outreach/deploy.sh` on EC2 via `aws ssm send-command` and polls up to 20 minutes.

---

## 4. Concrete Infra / Config Bugs & Mismatches to Fix

1. **ECR Lifecycle Policy Bug (`infra/aws/ecr.tf` vs `.github/workflows/ci.yml`):**
   - `ecr.tf` expires images matching `tagPrefixList = ["sha-", "v"]`, but `ci.yml` pushes bare `${{ github.sha }}` (no `sha-` prefix). Tagged images accumulate forever.
2. **Hardcoded Prod CORS Origin (`src/dashboard/backend/main.py:99`):**
   - Production `allow_origins` is hardcoded to `["https://deeptech-outreach.com"]` instead of reading `APP_DOMAIN` / `PUBLIC_BASE_URL`.
3. **Dev/Test Packages Shipped in Prod Docker Image (`pyproject.toml` & `requirements.txt`):**
   - `pytest`, `black`, `isort`, `mypy`, `ruff`, `pre-commit`, `hypothesis`, `factory-boy`, `aiosqlite` are in core dependencies / `requirements.txt`, bloating the production image.
4. **Local Terraform State (`infra/aws/versions.tf`):**
   - S3/DynamoDB remote state backend is commented out (risk of state loss or team collision).
5. **Host Config Drift on Deploy:**
   - CI/CD only pulls the new image and runs the existing `/opt/deeptech-outreach/deploy.sh`; updates to `docker-compose.prod.yml`, `Caddyfile`, `deploy.sh`, or `backup.sh` are **not** delivered by CI and require manual `install.sh` (which also defaults to `raw.githubusercontent.com/...` and fails if the repo is private).
6. **Terraform / CloudFormation SG Drift:**
   - Enabling `OpenWeb=yes` in `https-and-backups.yaml` adds 80/443 SG rules that a subsequent `terraform apply` will delete unless `https_public = true` is also set in `terraform.tfvars`.
7. **Outdated `scripts/deploy.sh` & Stale `README.md` Snippets:**
   - `scripts/deploy.sh` uses legacy `docker-compose` v1 and prints wrong ports (`8000`/`5555` instead of `8090`/`5557`).
   - `README.md` step 4 shows an `aws secretsmanager put-secret-value` example that omits `secret_encryption_key` (running it verbatim breaks `deploy.sh` and orphans encrypted DB credentials) and instructs `alembic upgrade head` from root even though `alembic.ini` is at `src/alembic.ini`.
8. **Single-EC2 SPOF & Heavy Image Coupling:**
   - Postgres runs on the instance's EBS volume; Node 22 + HyperFrames + ffmpeg + Playwright are baked into the API/worker image solely because `content_studio` and `crawler` live in the same container.
