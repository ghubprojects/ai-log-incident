"""Khởi tạo 4 bảng cốt lõi: services, log_templates, log_records và incidents.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-23 18:15:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "services",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("tier", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name"),
    )

    op.create_table(
        "log_templates",
        sa.Column("template_id", sa.String(length=32), nullable=False),
        sa.Column("service", sa.String(length=100), nullable=False),
        sa.Column("template_pattern", sa.Text(), nullable=False),
        sa.Column("sample_message", sa.Text(), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("template_id"),
    )
    op.create_index("ix_log_templates_service", "log_templates", ["service"], unique=False)

    op.create_table(
        "log_records",
        sa.Column("id", _BIGINT_PK, autoincrement=True, nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service", sa.String(length=100), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column("sanitized_message", sa.Text(), nullable=False),
        sa.Column("masked_count", sa.Integer(), nullable=False),
        sa.Column("template_id", sa.String(length=32), nullable=False),
        sa.Column("attributes", _JSON_COMPAT, nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["log_templates.template_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_log_records_timestamp", "log_records", ["timestamp"], unique=False)
    op.create_index("ix_log_records_service", "log_records", ["service"], unique=False)
    op.create_index("ix_log_records_level", "log_records", ["level"], unique=False)
    op.create_index("ix_log_records_trace_id", "log_records", ["trace_id"], unique=False)
    op.create_index("ix_log_records_template_id", "log_records", ["template_id"], unique=False)
    op.create_index(
        "ix_log_records_service_timestamp",
        "log_records",
        ["service", "timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_log_records_level_timestamp",
        "log_records",
        ["level", "timestamp"],
        unique=False,
    )
    op.create_index(
        "ix_log_records_template_timestamp",
        "log_records",
        ["template_id", "timestamp"],
        unique=False,
    )

    op.create_table(
        "incidents",
        sa.Column("incident_id", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("root_cause_service", sa.String(length=100), nullable=True),
        sa.Column("impacted_services", _JSON_COMPAT, nullable=False),
        sa.Column("blast_radius", _JSON_COMPAT, nullable=False),
        sa.Column("suspected_cause", sa.Text(), nullable=True),
        sa.Column("runbook_id", sa.String(length=32), nullable=True),
        sa.Column("anomaly_score", sa.Float(), nullable=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("incident_id"),
    )
    op.create_index("ix_incidents_status", "incidents", ["status"], unique=False)
    op.create_index("ix_incidents_severity", "incidents", ["severity"], unique=False)
    op.create_index(
        "ix_incidents_error_category", "incidents", ["error_category"], unique=False
    )
    op.create_index(
        "ix_incidents_root_cause_service", "incidents", ["root_cause_service"], unique=False
    )
    op.create_index("ix_incidents_window_start", "incidents", ["window_start"], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            "CREATE INDEX ix_log_records_timestamp_brin ON log_records USING brin (timestamp)"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_log_records_timestamp_brin")

    op.drop_table("incidents")
    op.drop_table("log_records")
    op.drop_table("log_templates")
    op.drop_table("services")
