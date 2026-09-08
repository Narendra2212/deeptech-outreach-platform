# DeepTech Startup Outreach Platform

A **production-ready, automated platform** for discovering and engaging with funding opportunities, accelerators, grants, investors, and startup programs worldwide — optimized for DeepTech sectors including AI, Drones, Robotics, Aerospace, Defence Tech, and Industrial Automation.

## Features

### 17 Production Modules

| Module | Description | Status |
|--------|-------------|--------|
| **Global Web Crawler** | Multi-source web crawling (Scrapy + Playwright) | ✅ |
| **Opportunity Collector** | Accelerators, incubators, grants, competitions | ✅ |
| **Government Grant Collector** | DST, MeitY, Startup India, DRDO, iDEX, EU, NASA, etc. | ✅ |
| **Investor Finder** | VC firms, angels, corporate funds, family offices | ✅ |
| **Startup Database** | DeepTech startup discovery and tracking | ✅ |
| **LinkedIn Discovery** | Public profile discovery (no login automation) | ✅ |
| **Email Verification** | MX, SMTP validation + disposable detection | ✅ |
| **AI Ranking Engine** | ML-powered opportunity scoring & ranking | ✅ |
| **AI Outreach Generator** | GPT-4 powered personalized emails & applications | ✅ |
| **CRM** | Application tracking with history & reminders | ✅ |
| **Dashboard** | FastAPI backend with filtering & export | ✅ |
| **Scheduler** | Celery-based daily/weekly/monthly automation | ✅ |
| **Deduplication** | Fuzzy matching & automatic merge | ✅ |
| **Search Engines** | Google, Bing, DuckDuckGo, SerpAPI integration | ✅ |
| **Data Export** | CSV, Excel, JSON, PDF generation | ✅ |
| **CLI** | Typer-based command line interface | ✅ |
| **CI/CD** | GitHub Actions + Docker deployment | ✅ |

## Supported Countries

India, USA, Canada, UK, Germany, France, Netherlands, Switzerland, Israel, Singapore, Japan, South Korea, Australia, New Zealand, UAE, Saudi Arabia, Qatar, Norway, Sweden, Finland, Denmark, Italy, Spain, Portugal, Ireland, Belgium, Austria, Poland, Estonia, Lithuania, Latvia, Brazil

## Supported Sectors

- AI / Machine Learning
- Drones / UAV
- Robotics / Automation
- Computer Vision
- Aerospace / Space Tech
- Industrial Automation
- Defence Tech
- Manufacturing AI
- Autonomous Systems
- Industrial Inspection
- Firefighting Robotics
- Smart City
- DeepTech Hardware
- Edge AI
- IoT
- Industrial AI

## Quick Start

### Prerequisites

- Python 3.11+
- PostgreSQL 15+
- Redis 7+
- Docker & Docker Compose (optional)

### Installation

```bash
# Clone repository
git clone https://github.com/your-org/deeptech-outreach-platform.git
cd deeptech-outreach-platform

# Run setup script
chmod +x scripts/setup.sh
./scripts/setup.sh

# Or manually:
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium

# Configure environment
cp .env.example .env
# Edit .env with your API keys
```

### Database Setup

```bash
# Create database
createdb deeptech_outreach

# Run migrations (if using Alembic)
alembic upgrade head

# Or auto-create tables on first run
python -c "import asyncio; from src.database.connection import engine; from src.database.models import Base; asyncio.run(engine.begin().run_sync(Base.metadata.create_all))"
```

### Running the Platform

```bash
# Start dashboard API
uvicorn src.dashboard.backend.main:app --reload

# Or use CLI
deeptech dashboard

# Run crawler manually
deeptech crawl --sector ai --sector drone --country india --country usa

# Run full crawl
deeptech crawl --full

# Export data
deeptech export opportunities --format csv
```

### Docker Deployment (local)

```bash
# Start all services
docker-compose -f docker/docker-compose.yml up -d

# Access:
# API: http://localhost:8090 (see DEEPTECH_INTEGRATION.md for why this
# is remapped from the container-internal 8000 in this monorepo)
# Flower (Celery monitoring): http://localhost:5557
# API Docs: http://localhost:8090/docs
```

## AWS Deployment

This project deploys to AWS as a single EC2 instance running the full
stack via Docker Compose (`docker/docker-compose.prod.yml`) — API, Celery
worker, Celery beat, Postgres, Redis, and Flower, all as containers on one
host. This is the cost-optimized tier (~$35-40/month: one t3.medium +
EBS + a public IPv4 address) rather than a managed multi-service setup
(ECS Fargate + RDS + ElastiCache, ~$100-150/month) — see
`infra/aws/README.md` for the tradeoffs and how to move to the managed
tier later if this outgrows a single box.

### One-time setup

1. **Provision infrastructure with Terraform:**
   ```bash
   cd infra/aws
   cp terraform.tfvars.example terraform.tfvars
   # edit terraform.tfvars: set github_repository, and optionally
   # api_public / api_public_port if you want the API reachable from
   # the internet (default is closed -- access via SSM port forwarding).
   terraform init
   terraform plan   # review what will be created
   terraform apply
   ```
   This creates: an ECR repo, a single EC2 instance (Amazon Linux 2023,
   t3.medium) with Docker pre-installed via user-data, an Elastic IP,
   two Secrets Manager secrets (DB credentials + app secrets, both
   randomly generated), and a GitHub OIDC IAM role scoped to this repo.

2. **Note the Terraform outputs** — you'll need them for GitHub:
   ```bash
   terraform output
   ```

3. **Configure the GitHub repository** (Settings → Secrets and variables →
   Actions → Variables tab — these are non-secret identifiers, safe as
   repo variables rather than secrets):
   - `AWS_DEPLOY_ROLE_ARN` = `terraform output github_deploy_role_arn`
   - `AWS_REGION` = e.g. `us-east-1`
   - `ECR_REPOSITORY_NAME` = e.g. `deeptech-outreach`
   - `EC2_INSTANCE_ID` = `terraform output instance_id`
   - `DB_SECRET_ARN` = `terraform output db_secret_arn`
   - `APP_SECRET_ARN` = `terraform output app_secret_arn`

4. **Fill in real third-party API keys** (Terraform creates the app
   secret with empty placeholders for these — it never sees or stores
   your real keys):
   ```bash
   aws secretsmanager put-secret-value \
     --secret-id "$(terraform output -raw app_secret_arn)" \
     --secret-string '{"secret_key":"<keep the generated one, see below>","api_key":"<keep the generated one>","openai_api_key":"sk-...","google_api_key":"...","google_cse_id":"...","bing_api_key":"...","serpapi_key":"..."}'
   ```
   Get the Terraform-generated `secret_key`/`api_key` first with
   `aws secretsmanager get-secret-value --secret-id "$(terraform output -raw app_secret_arn)"`
   so you don't overwrite them.

5. **Push to `main`** — the `deploy` job in `.github/workflows/ci.yml`
   builds the image, pushes it to ECR, and triggers `deploy.sh` on the
   instance via AWS Systems Manager (no SSH key or open port required).

### Accessing the API

By default the API is **not** exposed to the public internet. Reach it
via SSM port forwarding:
```bash
aws ssm start-session --target <instance-id> \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8000"],"localPortNumber":["8000"]}'
# then browse http://localhost:8000/docs
```
Set `api_public = true` in `terraform.tfvars` (and re-apply) if you want
it reachable directly at `http://<elastic-ip>:8000` instead — note this
has no TLS/HTTPS in this tier; put a domain + reverse proxy + cert in
front of it yourself if you go this route, or use the `X-API-Key` header
(see `API_KEY` below) so it isn't wide open even without TLS.

## Architecture

```
deeptech_outreach_platform/
├── src/
│   ├── config/           # Settings, constants, enums
│   ├── database/         # SQLAlchemy models & connection
│   ├── utils/            # Logging, validators, HTTP client, cache
│   ├── search_engines/   # Google, Bing, DDG, SerpAPI
│   ├── crawler/          # Scrapy spiders & pipelines
│   │   ├── spiders/      # Opportunity, Government, Investor, Startup
│   │   ├── pipelines/    # Validation, Deduplication, Storage, Export
│   │   └── middlewares/  # Rate limiting, Proxy, robots.txt
│   ├── grants/           # Government portal collector
│   ├── investors/        # Investor discovery
│   ├── startups/         # Startup database collector
│   ├── linkedin/         # Public profile discovery
│   ├── email_verification/  # MX/SMTP validation
│   ├── ai_engine/        # Ranking & scoring
│   ├── outreach/         # AI content generation
│   ├── crm/              # Application tracking
│   ├── dashboard/        # FastAPI backend
│   ├── scheduler/        # Celery tasks
│   ├── deduplication/    # Fuzzy matching engine
│   ├── output/           # Data export
│   └── cli/              # Typer CLI
├── tests/                # Unit & integration tests
├── docker/               # Dockerfile & compose
├── scripts/              # Setup, test, deploy scripts
└── .github/workflows/    # CI/CD pipeline
```

## API Endpoints

### Opportunities
- `GET /api/opportunities` - List with filters
- `GET /api/opportunities/{id}` - Get details
- `POST /api/opportunities/{id}/rank` - Rank against profile

### Investors
- `GET /api/investors` - List with filters

### CRM
- `GET /api/crm/applications` - List applications
- `POST /api/crm/applications` - Create application
- `GET /api/crm/stats` - Dashboard statistics

### Export
- `GET /api/export/{type}?format=csv|excel|json`

### Health
- `GET /health` - Health check

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DATABASE_URL` | PostgreSQL connection | `postgresql://postgres:postgres@localhost:5432/deeptech_outreach` |
| `REDIS_URL` | Redis connection | `redis://localhost:6379/0` |
| `API_KEY` | Shared secret required in `X-API-Key` header for all routes except `/health`. Unset = no auth (local dev only). | - |
| `GOOGLE_API_KEY` | Google Custom Search API | - |
| `GOOGLE_CSE_ID` | Google Custom Search Engine ID | - |
| `BING_API_KEY` | Bing Search API | - |
| `OPENAI_API_KEY` | OpenAI API for outreach generation | - |
| `CELERY_BROKER_URL` | Celery message broker | `redis://localhost:6379/1` |
| `PROXY_URL` | HTTP proxy (optional) | - |

## Scheduled Tasks

| Task | Schedule | Description |
|------|----------|-------------|
| Daily Crawl | 2:00 AM | Full web crawl |
| Weekly Deep Crawl | Sunday 3:00 AM | Comprehensive sector crawl |
| Email Verification | 4:00 AM | Batch verify pending emails |
| Deduplication | Monday 5:00 AM | Merge duplicate records |
| AI Ranking | 6:00 AM | Generate opportunity scores |

## Compliance & Ethics

- **Respects robots.txt** on all crawled domains
- **No authenticated page scraping** — only public data
- **No CAPTCHA bypass** — uses rate limiting and delays
- **No paywall bypass** — respects content restrictions
- **No private PII collection** — only business contact information
- **Rate limiting** — configurable delays between requests
- **Proxy support** — for distributed crawling

## Development

```bash
# Run tests
pytest tests/unit -v

# Run with coverage
pytest --cov=src --cov-report=html

# Code formatting
black src tests
isort src tests

# Linting
ruff check src tests
mypy src

# Pre-commit hooks
pre-commit install
pre-commit run --all-files
```

## Tech Stack

- **Python 3.11+** — Core language
- **Scrapy + Playwright** — Web crawling
- **FastAPI** — API framework
- **SQLAlchemy 2.0 + asyncpg** — Database ORM
- **PostgreSQL 15** — Primary database
- **Redis 7** — Caching & message broker
- **Celery + Flower** — Task queue & monitoring
- **Sentence Transformers** — AI ranking
- **OpenAI GPT-4** — Outreach generation
- **Docker + Docker Compose** — Containerization
- **GitHub Actions** — CI/CD

## License

MIT License — see LICENSE file for details.

## Support

For issues and feature requests, please open a GitHub issue or contact the DeepTech Outreach team.
