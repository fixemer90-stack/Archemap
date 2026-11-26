"""Archemap — FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from app.api.middleware import RateLimitMiddleware, RequestLoggingMiddleware
from app.api.v1 import api_router
from app.config import settings
from app.core.exceptions import (
    ArchemapError,
    AuthorizationError,
    CheckoutDisabledError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.infrastructure.observability import configure_metrics
from app.modules.analytics.landing_documents import LandingDocumentSignalMiddleware, omit_signal_access_log

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown events."""
    logger.info("Starting Archemap", env=settings.APP_ENV)
    # ── startup ──
    from app.infrastructure.database import engine
    from app.infrastructure.redis import get_redis_client

    # verify redis connection
    redis_client = get_redis_client()
    try:
        await redis_client.ping()
        logger.info("Redis connection established")
    except Exception:
        logger.warning("Redis unavailable on startup")
    finally:
        await redis_client.aclose()

    yield

    # ── shutdown ──
    await engine.dispose()
    logger.info("Archemap stopped")


def create_app() -> FastAPI:
    configure_metrics(
        endpoint=settings.OTEL_EXPORTER_OTLP_METRICS_ENDPOINT,
        service_name=settings.OTEL_SERVICE_NAME,
    )
    application = FastAPI(
        title="Archemap API",
        version="0.1.0",
        docs_url="/docs" if settings.APP_DEBUG else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    # ── middleware (order matters: last added = first executed) ──
    application.add_middleware(RequestLoggingMiddleware)
    application.add_middleware(RateLimitMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── exception handlers ──
    @application.exception_handler(ArchemapError)
    async def archemap_error_handler(request: object, exc: ArchemapError) -> object:
        from fastapi.responses import JSONResponse

        status_map: dict[type[ArchemapError], int] = {
            NotFoundError: 404,
            ConflictError: 409,
            AuthorizationError: 401,
            ValidationError: 422,
            CheckoutDisabledError: 503,
        }
        status_code = status_map.get(type(exc), 400)
        return JSONResponse(status_code=status_code, content={"detail": exc.message, "code": exc.code})

    # ── routes ──
    application.include_router(api_router, prefix="/api/v1")

    # ── observability ──
    if settings.SENTRY_DSN:
        import sentry_sdk

        sentry_sdk.init(dsn=settings.SENTRY_DSN, traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE)

    FastAPIInstrumentor.instrument_app(application)
    application.add_middleware(LandingDocumentSignalMiddleware)
    omit_signal_access_log()

    return application


app = create_app()


def run() -> None:  # pragma: no cover
    """CLI entry point invoked via `archemap` command."""
    uvicorn.run(
        "app.main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=settings.APP_DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
    )


if __name__ == "__main__":
    run()
