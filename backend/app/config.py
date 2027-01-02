"""Application settings loaded from environment variables / .env file."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_REPOSITORY_ROOT = _BACKEND_ROOT.parent
_ENV_FILES = (_BACKEND_ROOT / ".env", _REPOSITORY_ROOT / ".env")

MonitorMinutes = Annotated[int, Field(ge=1, le=1440)]
MonitorIntervalSeconds = Annotated[int, Field(ge=30, le=3600)]
PositiveSeconds = Annotated[int, Field(ge=1, le=86400)]
GenerationAttempts = Annotated[int, Field(ge=1, le=20)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ───────────────────────────────────────────────────
    APP_ENV: str = "development"
    APP_DEBUG: bool = False
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    SECRET_KEY: str = "change-me"
    ALLOWED_ORIGINS: list[str] = ["http://localhost:3000"]

    # ── Database ──────────────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+asyncpg://archemap:archemap@localhost:5432/archemap"
    DATABASE_POOL_SIZE: int = 20
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_ECHO: bool = False

    # ── Redis ─────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_CACHE_TTL: int = 300

    # ── Auth / VK ID ──────────────────────────────────────────────────
    VK_CLIENT_ID: str = ""
    VK_CLIENT_SECRET: str = ""
    VK_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/vk/callback"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # ── Stripe ────────────────────────────────────────────────────────
    STRIPE_SECRET_KEY: str = ""
    STRIPE_PUBLISHABLE_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""

    # ── Checkout / YooKassa ───────────────────────────────────────────
    CHECKOUT_ENABLED: bool = False
    YOOKASSA_SHOP_ID: str = ""
    YOOKASSA_SECRET_KEY: str = ""
    YOOKASSA_WEBHOOK_SECRET: str = ""
    YOOKASSA_PROVENANCE_ENABLED: bool = False
    YOOKASSA_MERCHANT_BINDING_ID: UUID | None = None
    YOOKASSA_PAYMENT_MODE: Literal["test", "live"] | None = None

    # ── Business monitoring / outbound analytics ───────────────────────
    BUSINESS_MONITORING_ENABLED: bool = False
    REPORT_INTERACTION_ENABLED: bool = False
    BUSINESS_NATAL_CHART_CAPTURE_ENABLED: bool = False
    LANDING_DOCUMENT_COUNTER_ENABLED: bool = False
    LANDING_DOCUMENT_REDIS_URL: str | None = None
    BUSINESS_MONITORING_COVERAGE_SINCE: AwareDatetime | None = None
    BUSINESS_ACQUISITION_READ_ENABLED: bool = False
    BUSINESS_ACQUISITION_CAPTURE_ENABLED: bool = False
    BUSINESS_ACQUISITION_REDIS_URL: str | None = None
    BUSINESS_ACQUISITION_EPOCH_TOKEN: str | None = None
    BUSINESS_ACQUISITION_EPOCH_STARTED_AT: AwareDatetime | None = None

    BUSINESS_NATAL_CHART_COVERAGE_SINCE: AwareDatetime | None = None
    BUSINESS_REPORT_OPENS_COVERAGE_SINCE: AwareDatetime | None = None
    BUSINESS_REPORT_INTERACTION_COVERAGE_SINCE: AwareDatetime | None = None
    BUSINESS_ALERTS_ENABLED: bool = False
    BUSINESS_HERMES_NOTICE_FEED_ENABLED: bool = False
    YANDEX_METRICA_EXPORT_ENABLED: bool = False

    # ── OAuth / Yandex ID ──────────────────────────────────────────────
    YANDEX_CLIENT_ID: str = ""
    YANDEX_CLIENT_SECRET: str = ""
    YANDEX_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/oauth/yandex/callback"
    FRONTEND_URL: str = "http://localhost:3000"

    # ── Email / SMTP ───────────────────────────────────────────────────
    EMAIL_PROVIDER: str = "console"  # "console" or "smtp"
    AUTO_VERIFY_EMAIL: bool = False
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_USE_TLS: bool = True
    SMTP_FROM_EMAIL: str = "noreply@archemap.com"
    SMTP_FROM_NAME: str = "Archemap"

    # ── Celery ────────────────────────────────────────────────────────
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    # ── LLM narrative layer ───────────────────────────────────────────
    self_v3_write_enabled: bool = False
    LLM_ENABLED: bool = False
    LLM_PROVIDER: str = "mock"
    LLM_MODEL: str = "mock-self-v1"
    LLM_API_KEY: str = ""
    LLM_TIMEOUT_SECONDS: int = 30
    LLM_MAX_RETRIES: int = 2

    # ── Career report rollout ──────────────────────────────────────────
    CAREER_REPORT_ENABLED: bool = False
    CAREER_EXPERT_ENABLED: bool = False
    CAREER_EXPERT_ALL_USERS: bool = False
    CAREER_EXPERT_USER_IDS: frozenset[UUID] = Field(default_factory=frozenset, repr=False)
    CAREER_EXPERT_CALLS: int = Field(default=4, ge=2, le=4)
    CAREER_STUCK_AFTER_MINUTES: int = 20
    CAREER_VALIDATOR_ALERT_THRESHOLD: int = 5
    CAREER_MONITOR_WINDOW_MINUTES: int = 15
    CAREER_LLM_INPUT_COST_PER_MILLION: float = 0.0
    CAREER_LLM_OUTPUT_COST_PER_MILLION: float = 0.0

    # ── Child report rollout ───────────────────────────────────────────
    CHILD_REPORT_ENABLED: bool = False
    CHILD_GENERATION_MAX_ATTEMPTS: GenerationAttempts = 3
    CHILD_GENERATION_LEASE_SECONDS: PositiveSeconds = 900
    CHILD_GENERATION_RETRY_BASE_SECONDS: PositiveSeconds = 30
    CHILD_GENERATION_DISPATCH_LEASE_SECONDS: PositiveSeconds = 120
    CHILD_GENERATION_RECONCILE_INTERVAL_SECONDS: MonitorIntervalSeconds = 60

    OTEL_EXPORTER_OTLP_METRICS_ENDPOINT: str = ""
    OTEL_SERVICE_NAME: str = "archemap-api"

    # ── Tarot read surface and confirmed natal cache ───────────────────
    TAROT_ENABLED: bool = False
    TAROT_GENERATION_ENABLED: bool = False
    TAROT_GUIDEBOOK_RESOURCE_SHA256: str = ""
    TAROT_CONTEXT_HMAC_KEY: SecretStr | None = None
    TAROT_CONTEXT_HMAC_KEY_VERSION: str = "v1"

    # ── Birth-data refinement rollout ─────────────────────────────────
    BIRTH_DATA_REFINEMENT_ENABLED: bool = False
    BIRTH_DATA_REFINEMENT_MONITOR_EXPORTER: bool = False
    BIRTH_DATA_REFINEMENT_STUCK_AFTER_MINUTES: MonitorMinutes = 20
    BIRTH_DATA_REFINEMENT_MONITOR_WINDOW_MINUTES: MonitorMinutes = 15
    BIRTH_DATA_REFINEMENT_MONITOR_INTERVAL_SECONDS: MonitorIntervalSeconds = 300

    # ── Sentry ────────────────────────────────────────────────────────
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1

    # ── Rate Limiting ────────────────────────────────────────────────
    RATE_LIMIT_GLOBAL_PER_MINUTE: int = 300
    RATE_LIMIT_ANONYMOUS_PER_MINUTE: int = 60
    RATE_LIMIT_LOGIN_MAX_ATTEMPTS: int = 15
    RATE_LIMIT_LOGIN_WINDOW_SECONDS: int = 900  # 15 minutes
    RATE_LIMIT_GEOCODE_PER_MINUTE: int = 90

    # ── Logging ───────────────────────────────────────────────────────
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"

    def career_expert_enabled_for(self, user_id: UUID) -> bool:
        return self.CAREER_EXPERT_ENABLED and (self.CAREER_EXPERT_ALL_USERS or user_id in self.CAREER_EXPERT_USER_IDS)

    @model_validator(mode="after")
    def reject_production_email_auto_verification(self) -> Settings:
        if self.APP_ENV == "production" and self.AUTO_VERIFY_EMAIL:
            raise ValueError("AUTO_VERIFY_EMAIL must be false in production")
        return self


settings = Settings()

# ── Production guards ────────────────────────────────────────────────
if settings.APP_ENV == "production":
    from app.core.secrets import validate_secrets

    errors = validate_secrets("production")
    if errors:
        raise RuntimeError(f"Secrets validation failed: {'; '.join(errors)}")
elif settings.APP_ENV == "staging":
    from app.core.secrets import validate_secrets

    validate_secrets("staging")
