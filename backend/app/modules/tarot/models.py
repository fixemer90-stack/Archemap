"""PostgreSQL storage for the E27 owned reading graph."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base

QUESTION_SPREADS = "('single', 'situation', 'relationship')"
STATES = "('queued', 'running', 'ready', 'failed')"
ACTIVE_ATTEMPT_FK = "fk_tarot_readings_active_attempt"


class TarotReading(Base):
    __tablename__ = "tarot_readings"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "kind", "day_msk", name="uq_tarot_readings_daily_slot"),
        sa.UniqueConstraint("user_id", "id", name="uq_tarot_readings_owner_id"),
        sa.ForeignKeyConstraint(
            ["id", "active_no"],
            ["tarot_attempts.reading_id", "tarot_attempts.no"],
            name=ACTIVE_ATTEMPT_FK,
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        sa.CheckConstraint(
            "(kind = 'daily' AND spread = 'daily' AND question IS NULL AND question_digest IS NULL) OR "
            f"(kind = 'question' AND spread IN {QUESTION_SPREADS} AND question IS NOT NULL "
            "AND question ~ '[^[:space:]]' AND question_digest IS NOT NULL AND octet_length(question_digest) = 32)",
            name="ck_tarot_readings_kind_spread_question",
        ),
        sa.CheckConstraint(
            "CASE WHEN jsonb_typeof(cards) = 'array' THEN jsonb_array_length(cards) = "
            "CASE WHEN spread IN ('single', 'daily') THEN 1 ELSE 3 END ELSE false END",
            name="ck_tarot_readings_cards_shape",
        ),
        sa.CheckConstraint(
            f"state IN {STATES} AND ((state = 'ready' AND body IS NOT NULL AND body ~ '[^[:space:]]') "
            "OR (state <> 'ready' AND body IS NULL))",
            name="ck_tarot_readings_state_body",
        ),
        sa.CheckConstraint("active_no > 0", name="ck_tarot_readings_active_no"),
        sa.CheckConstraint("octet_length(input_digest) = 32", name="ck_tarot_readings_input_digest"),
        sa.Index("ix_tarot_readings_history", "user_id", sa.text("created_at DESC"), sa.text("id DESC")),
        sa.Index(
            "ix_tarot_readings_exact_question",
            "user_id",
            "question_digest",
            sa.text("created_at DESC"),
            sa.text("id DESC"),
            postgresql_where=sa.text("kind = 'question'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(sa.Text)
    day_msk: Mapped[date]
    spread: Mapped[str] = mapped_column(sa.Text)
    question: Mapped[str | None] = mapped_column(sa.Text)
    question_digest: Mapped[bytes | None]
    deck_version: Mapped[str] = mapped_column(sa.Text)
    draw_version: Mapped[str] = mapped_column(sa.Text)
    cards: Mapped[list[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))
    natal: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    context_version: Mapped[str] = mapped_column(sa.Text)
    guidebook_version: Mapped[str] = mapped_column(sa.Text)
    resource_sha256: Mapped[str] = mapped_column(sa.String(64))
    prompt_version: Mapped[str] = mapped_column(sa.Text)
    provider: Mapped[str] = mapped_column(sa.Text)
    model: Mapped[str] = mapped_column(sa.Text)
    input_digest: Mapped[bytes]
    state: Mapped[str] = mapped_column(sa.Text)
    active_no: Mapped[int]
    body: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())


class TarotAttempt(Base):
    __tablename__ = "tarot_attempts"
    __table_args__ = (
        sa.UniqueConstraint("reading_id", "no", name="uq_tarot_attempts_reading_no"),
        sa.CheckConstraint("no > 0", name="ck_tarot_attempts_no"),
        sa.CheckConstraint(f"state IN {STATES}", name="ck_tarot_attempts_state"),
        sa.CheckConstraint("octet_length(input_digest) = 32", name="ck_tarot_attempts_input_digest"),
        sa.Index(
            "uq_tarot_attempts_active",
            "reading_id",
            unique=True,
            postgresql_where=sa.text("state IN ('queued', 'running')"),
        ),
        sa.Index("ix_tarot_attempts_enqueue", "state", "next_enqueue_at"),
        sa.Index("ix_tarot_attempts_lease", "state", "lease_until"),
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid(), primary_key=True, default=uuid4)
    reading_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tarot_readings.id", ondelete="CASCADE"))
    no: Mapped[int]
    state: Mapped[str] = mapped_column(sa.Text)
    next_enqueue_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    lease_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    dispatch_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(sa.Text)
    input_digest: Mapped[bytes]
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())


class TarotRequest(Base):
    __tablename__ = "tarot_requests"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["user_id", "reading_id"],
            ["tarot_readings.user_id", "tarot_readings.id"],
            name="fk_tarot_requests_owner_reading",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("operation IN ('question', 'daily', 'retry')", name="ck_tarot_requests_operation"),
        sa.CheckConstraint("accepted_no > 0", name="ck_tarot_requests_accepted_no"),
        sa.CheckConstraint("octet_length(payload_digest) = 32", name="ck_tarot_requests_payload_digest"),
        sa.Index("ix_tarot_requests_owner_reading", "user_id", "reading_id"),
    )

    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    request_key: Mapped[UUID] = mapped_column(primary_key=True)
    operation: Mapped[str] = mapped_column(sa.Text)
    payload_digest: Mapped[bytes]
    reading_id: Mapped[UUID]
    accepted_no: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())


class TarotJournal(Base):
    __tablename__ = "tarot_journal"
    __table_args__ = (sa.CheckConstraint("revision > 0", name="ck_tarot_journal_revision"),)

    reading_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tarot_readings.id", ondelete="CASCADE"), primary_key=True)
    note: Mapped[str | None] = mapped_column(sa.Text)
    favorite: Mapped[bool] = mapped_column(server_default=sa.false())
    revision: Mapped[int] = mapped_column(server_default=sa.text("1"))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())


class TarotContext(Base):
    __tablename__ = "tarot_contexts"
    __table_args__ = (
        sa.CheckConstraint("octet_length(source_digest) = 32", name="ck_tarot_contexts_source_digest"),
        sa.Index("ix_tarot_contexts_profile", "profile_id"),
    )

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[UUID] = mapped_column(sa.ForeignKey("person_profiles.id", ondelete="CASCADE"), primary_key=True)
    source_digest: Mapped[bytes]
    source_key_version: Mapped[str] = mapped_column(sa.Text)
    engine_version: Mapped[str] = mapped_column(sa.Text)
    natal: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), server_default=sa.func.now())
