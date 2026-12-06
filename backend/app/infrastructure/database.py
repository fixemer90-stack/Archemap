"""Async SQLAlchemy engine, session factory, and declarative base."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import ConnectionPoolEntry

from app.config import settings


class _PoolDiagnosticFilter(logging.Filter):
    """Keep the pool event and severity, not the driver message or traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple("[redacted]" if isinstance(arg, BaseException) else arg for arg in record.args)
        record.exc_info = None
        record.exc_text = None
        return True


engine = create_async_engine(
    settings.DATABASE_URL,
    pool_size=settings.DATABASE_POOL_SIZE,
    max_overflow=settings.DATABASE_MAX_OVERFLOW,
    echo=settings.DATABASE_ECHO,
    hide_parameters=True,
    logging_name="archemap_app",
    pool_pre_ping=True,
    pool_logging_name="archemap_app",
)
# Scope both filters to this engine. hide_parameters does not cover result
# rows or pool exceptions. Keep INFO SQL and the pool event/severity; the
# named pool logger survives pool recreation on dispose.
logging.getLogger("sqlalchemy.engine.Engine.archemap_app").addFilter(lambda record: record.levelno >= logging.INFO)
logging.getLogger("sqlalchemy.pool.impl.AsyncAdaptedQueuePool.archemap_app").addFilter(_PoolDiagnosticFilter())


class DatabaseConnectionError(RuntimeError):
    """A driver connection attempt failed without exposing its diagnostics."""


@event.listens_for(engine.sync_engine, "do_connect")
def _connect(
    dialect: Dialect, _record: ConnectionPoolEntry, args: list[Any], params: dict[str, Any]
) -> DBAPIConnection:
    try:
        return dialect.connect(*args, **params)
    except OSError:
        # A driver connect can raise a plain OSError (e.g. ENETUNREACH).
        # Translate here, not around arbitrary request code, and do not chain it.
        pass
    raise DatabaseConnectionError("Database connection failed")


async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""
