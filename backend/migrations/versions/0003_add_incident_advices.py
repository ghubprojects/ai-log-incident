"""Bổ sung bảng incident_advices lưu kết quả tư vấn AI bất đồng bộ cho sự cố.

Revision ID: 0003_add_incident_advices
Revises: 0002_add_anomaly_events
Create Date: 2026-12-24 10:20:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_add_incident_advices"
down_revision: str | None = "0002_add_anomaly_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "incident_advices",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("advisor_mode", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("root_cause_explanation", sa.Text(), nullable=False),
        sa.Column("recommended_steps", _JSON_COMPAT, nullable=False),
        sa.Column("citations", _JSON_COMPAT, nullable=False),
        sa.Column("raw_response", sa.Text(), nullable=False),
        sa.Column("fallback_reason", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.incident_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_incident_advices_incident_id", "incident_advices", ["incident_id"], unique=False
    )
    op.create_index("ix_incident_advices_status", "incident_advices", ["status"], unique=False)
    op.create_index(
        "ix_incident_advices_incident_created",
        "incident_advices",
        ["incident_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("incident_advices")
