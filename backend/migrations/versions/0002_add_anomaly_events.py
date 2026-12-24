"""Bổ sung bảng anomaly_events phục vụ lưu trữ sự kiện bất thường từ lõi ML.

Revision ID: 0002_add_anomaly_events
Revises: 0001_initial_schema
Create Date: 2026-12-24 08:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_anomaly_events"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "anomaly_events",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("service", sa.String(length=100), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("anomaly_score", sa.Float(), nullable=False),
        sa.Column("is_anomaly", sa.Boolean(), nullable=False),
        sa.Column("detector_mode", sa.String(length=32), nullable=False),
        sa.Column("reasons", _JSON_COMPAT, nullable=False),
        sa.Column("features", _JSON_COMPAT, nullable=False),
        sa.Column("incident_id", sa.String(length=32), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.incident_id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_anomaly_events_service", "anomaly_events", ["service"], unique=False)
    op.create_index(
        "ix_anomaly_events_window_start", "anomaly_events", ["window_start"], unique=False
    )
    op.create_index(
        "ix_anomaly_events_is_anomaly", "anomaly_events", ["is_anomaly"], unique=False
    )
    op.create_index(
        "ix_anomaly_events_incident_id", "anomaly_events", ["incident_id"], unique=False
    )
    op.create_index(
        "ix_anomaly_events_service_window",
        "anomaly_events",
        ["service", "window_start"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("anomaly_events")
