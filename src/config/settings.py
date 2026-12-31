"""Application settings using Pydantic Settings."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import Field, PostgresDsn, RedisDsn, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = Field(default="DeepTech Outreach Platform", alias="APP_NAME")
    app_env: str = Field(default="development", alias="APP_ENV")
    debug: bool = Field(default=False, alias="DEBUG")
    secret_key: str = Field(default="change-me", alias="SECRET_KEY")
    # When set, all API routes (except /health) require a matching
    # X-API-Key header. Left unset by default so local dev is unaffected;
    # production deployments should always set this.
    api_key: str | None = Field(default=None, alias="API_KEY")

    # The shared key predates user accounts. Once the first founder account
    # exists, set this to false so every action is tied to a person.
    allow_shared_api_key: bool = Field(default=True, alias="ALLOW_SHARED_API_KEY")
    company_name: str = Field(default="Aerora Dynamics Private Limited", alias="COMPANY_NAME")
    # Decides when a legal deadline has passed.
    company_timezone: str = Field(default="Asia/Kolkata", alias="COMPANY_TIMEZONE")
    # Address this service is reached at, for unsubscribe links in outreach.
    public_base_url: str | None = Field(default=None, alias="PUBLIC_BASE_URL")
    # Written on the server by backup.sh after each good backup.
    backup_status_file: str = Field(default="data/backup-status.json", alias="BACKUP_STATUS_FILE")
    # Where the company applies for grants from, and what it works on.
    company_country: str = Field(default="india", alias="COMPANY_COUNTRY")
    company_sectors: list[str] = Field(
        default=["drone", "ai", "robotics", "aerospace"], alias="COMPANY_SECTORS"
    )
    # Technology readiness level, 1 to 9. Unset means not yet assessed.
    company_trl: int | None = Field(default=None, ge=1, le=9, alias="COMPANY_TRL")
    # Cash held before the first recorded month, for runway in the weekly report.
    # Unset means unknown; it is never guessed.
    opening_cash: Decimal | None = Field(default=None, alias="OPENING_CASH")
    # Off by default because search providers may charge for each query.
    lead_discovery_nightly: bool = Field(default=False, alias="LEAD_DISCOVERY_NIGHTLY")
    investor_discovery_weekly: bool = Field(default=False, alias="INVESTOR_DISCOVERY_WEEKLY")
    # Most outreach emails sent in one day, over every campaign and person.
    outreach_daily_limit: int = Field(default=50, ge=1, le=500, alias="OUTREACH_DAILY_LIMIT")
    # Do not email the same address again within this many days across campaigns.
    outreach_cooldown_days: int = Field(default=7, ge=0, le=365, alias="OUTREACH_COOLDOWN_DAYS")

    # ERPNext: ledger, stock, purchasing and production.
    erp_base_url: str | None = Field(default=None, alias="ERP_BASE_URL")
    erp_api_key: str | None = Field(default=None, alias="ERP_API_KEY")
    erp_api_secret: str | None = Field(default=None, alias="ERP_API_SECRET")
    erp_company: str | None = Field(default=None, alias="ERP_COMPANY")

    # Bank transactions, read only.
    razorpayx_key_id: str | None = Field(default=None, alias="RAZORPAYX_KEY_ID")
    razorpayx_key_secret: str | None = Field(default=None, alias="RAZORPAYX_KEY_SECRET")
    razorpayx_account_number: str | None = Field(default=None, alias="RAZORPAYX_ACCOUNT_NUMBER")

    # Database
    database_url: PostgresDsn = Field(
        default="postgresql://postgres:postgres@localhost:5432/deeptech_outreach",
        alias="DATABASE_URL",
    )
    database_pool_size: int = Field(default=20, alias="DATABASE_POOL_SIZE")
    database_max_overflow: int = Field(default=10, alias="DATABASE_MAX_OVERFLOW")

    # Redis
    redis_url: RedisDsn = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    redis_password: str | None = Field(default=None, alias="REDIS_PASSWORD")

    # Celery
    celery_broker_url: str = Field(default="redis://localhost:6379/1", alias="CELERY_BROKER_URL")
    celery_result_backend: str = Field(
        default="redis://localhost:6379/2", alias="CELERY_RESULT_BACKEND"
    )
    celery_worker_concurrency: int = Field(default=4, alias="CELERY_WORKER_CONCURRENCY")

    # API
    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    api_workers: int = Field(default=4, alias="API_WORKERS")

    # Search Engines (Tavily free tier + SerpAPI free tier; DuckDuckGo zero-key fallback)
    tavily_api_key: str | None = Field(default=None, alias="TAVILY_API_KEY")
    serpapi_key: str | None = Field(default=None, alias="SERPAPI_KEY")

    # Language Models (Gemini free tier, Groq free tier, xAI Grok, OpenAI)
    llm_provider: str = Field(default="auto", alias="LLM_PROVIDER")
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-helium", alias="GEMINI_MODEL")
    groq_api_key: str | None = Field(default=None, alias="GROQ_API_KEY")
    groq_model: str = Field(default="llama-3.3-70b-versatile", alias="GROQ_MODEL")
    xai_api_key: str | None = Field(default=None, alias="XAI_API_KEY")
    xai_model: str = Field(default="grok-3-mini", alias="XAI_MODEL")

    # OpenAI
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4-turbo-preview", alias="OPENAI_MODEL")
    # Finds companies for email campaigns when OpenAI is the provider: it must support web search.
    openai_search_model: str = Field(default="gpt-4.1", alias="OPENAI_SEARCH_MODEL")
    # What the provider charges for a million tokens. Costs stay unknown without them.
    openai_price_in: Decimal | None = Field(default=None, alias="OPENAI_PRICE_IN", ge=0)
    openai_price_out: Decimal | None = Field(default=None, alias="OPENAI_PRICE_OUT", ge=0)
    # Tokens the agents may use in 24 hours. After that they use the platform's own text.
    agent_tokens: int = Field(default=200_000, alias="AGENT_TOKENS_A_DAY", ge=0)
    # The same for finding companies and writing campaign emails, counted apart.
    outreach_tokens: int = Field(default=1_000_000, alias="OUTREACH_TOKENS_A_DAY", ge=0)

    # Gmail (outreach dispatch). Send-only scope; see
    # src/integrations/gmail/client.py. Unset by default so no deployment can
    # send mail without the credentials being configured deliberately.
    gmail_client_id: str | None = Field(default=None, alias="GMAIL_CLIENT_ID")
    gmail_client_secret: str | None = Field(default=None, alias="GMAIL_CLIENT_SECRET")
    gmail_refresh_token: str | None = Field(default=None, alias="GMAIL_REFRESH_TOKEN")
    gmail_sender_address: str | None = Field(default=None, alias="GMAIL_SENDER_ADDRESS")

    # SMTP (GoDaddy, Zoho, Microsoft 365, or any custom-domain mailbox).
    # Shares the same env var names as Content Studio notifications.
    smtp_host: str | None = Field(default=None, alias="SMTP_HOST")
    smtp_port: str | None = Field(default=None, alias="SMTP_PORT")
    smtp_user: str | None = Field(default=None, alias="SMTP_USER")
    smtp_password: str | None = Field(default=None, alias="SMTP_PASSWORD")
    smtp_from: str | None = Field(default=None, alias="SMTP_FROM")
    # Optional IMAP reply sync for GoDaddy / custom-domain mailboxes
    # GoDaddy Workspace: imap.secureserver.net:993 | M365: outlook.office365.com:993
    imap_host: str | None = Field(default=None, alias="IMAP_HOST")
    imap_port: str | None = Field(default=None, alias="IMAP_PORT")
    campaigns_v2_dispatch_enabled: bool = Field(
        default=False, alias="CAMPAIGNS_V2_DISPATCH_ENABLED"
    )

    # Email Verification
    verify_emails: bool = Field(default=True, alias="VERIFY_EMAILS")
    smtp_timeout: int = Field(default=10, alias="SMTP_TIMEOUT")

    # Reading websites
    crawl_delay: float = Field(default=2.0, alias="CRAWL_DELAY")
    robotstxt_obey: bool = Field(default=True, alias="ROBOTSTXT_OBEY")
    user_agent: str = Field(
        default="DeepTechOutreachBot/1.0 (+https://deeptech-outreach.com/bot)",
        alias="USER_AGENT",
    )

    # Logging
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    log_format: str = Field(default="json", alias="LOG_FORMAT")

    # Output
    output_dir: Path = Field(default=Path("./data/output"), alias="OUTPUT_DIR")
    content_studio_mode: str = Field(default="embedded", alias="CONTENT_STUDIO_MODE")
    content_studio_url: str = Field(default="", alias="CONTENT_STUDIO_URL")
    primary_ui_path: str = Field(default="/ui", alias="PRIMARY_UI_PATH")
    agent_service_url: str = Field(default="", alias="AGENT_SERVICE_URL")
    agent_service_token: str = Field(default="", alias="AGENT_SERVICE_TOKEN")

    @property
    def is_content_studio_external(self) -> bool:
        return self.content_studio_mode.strip().lower() == "external"

    @field_validator("output_dir", mode="before")
    @classmethod
    def create_output_dir(cls, v: str | Path) -> Path:
        path = Path(v)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def is_development(self) -> bool:
        return self.app_env.lower() == "development"

    def refuse_weak_secrets(self) -> None:
        """The key that signs unsubscribe and media links must not be one anybody can look up."""
        if self.is_production and (self.secret_key == "change-me" or len(self.secret_key) < 32):
            raise RuntimeError("SECRET_KEY must be a random value of 32 characters or more")


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
