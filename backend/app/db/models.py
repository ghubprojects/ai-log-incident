"""Định nghĩa 5 bảng cốt lõi lưu trữ dịch vụ, mẫu log, nhật ký, bất thường và sự cố."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import BIGINT_PK, JSON_COMPAT, Base, vn_now


class ServiceModel(Base):
    """Danh mục dịch vụ trong sơ đồ phụ thuộc hệ thống."""

    __tablename__ = "services"

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    tier: Mapped[str] = mapped_column(String(50), nullable=False, default="application")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now, onupdate=vn_now
    )


class LogTemplateModel(Base):
    """Kho mẫu nhật ký chuẩn hóa được bóc tách bởi Drain3."""

    __tablename__ = "log_templates"

    template_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    service: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    template_pattern: Mapped[str] = mapped_column(Text, nullable=False)
    sample_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )


class LogRecordModel(Base):
    """Bản ghi nhật ký tập trung (chỉ lưu nội dung đã che mờ PII/Secret)."""

    __tablename__ = "log_records"
    __table_args__ = (
        Index("ix_log_records_service_timestamp", "service", "timestamp"),
        Index("ix_log_records_level_timestamp", "level", "timestamp"),
        Index("ix_log_records_template_timestamp", "template_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    service: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    sanitized_message: Mapped[str] = mapped_column(Text, nullable=False)
    masked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    template_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("log_templates.template_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSON_COMPAT, nullable=False, default=dict
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )


class IncidentModel(Base):
    """Hồ sơ ca sự cố đã được gom nhóm tương quan và khoanh vùng lỗi gốc."""

    __tablename__ = "incidents"

    incident_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN", index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="HIGH", index=True)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    root_cause_service: Mapped[str | None] = mapped_column(
        String(100), nullable=True, index=True
    )
    impacted_services: Mapped[list[str]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )
    blast_radius: Mapped[list[str]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )
    suspected_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    runbook_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now, onupdate=vn_now
    )


class AnomalyEventModel(Base):
    """Sự kiện bất thường theo cửa sổ thời gian của từng dịch vụ."""

    __tablename__ = "anomaly_events"
    __table_args__ = (
        Index("ix_anomaly_events_service_window", "service", "window_start"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    service: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    anomaly_score: Mapped[float] = mapped_column(Float, nullable=False)
    is_anomaly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True
    )
    detector_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="hybrid")
    reasons: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    features: Mapped[dict[str, Any]] = mapped_column(
        JSON_COMPAT, nullable=False, default=dict
    )
    incident_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("incidents.incident_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )


class IncidentAdviceModel(Base):
    """Kết quả tư vấn xử lý sự cố được sinh bất đồng bộ từ RAG + Local LLM."""

    __tablename__ = "incident_advices"
    __table_args__ = (
        Index("ix_incident_advices_incident_created", "incident_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("incidents.incident_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", index=True
    )
    advisor_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="structured_fallback"
    )
    model_name: Mapped[str] = mapped_column(
        String(128), nullable=False, default="structured-rag-v1"
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    root_cause_explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_steps: Mapped[list[str]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )
    raw_response: Mapped[str] = mapped_column(Text, nullable=False, default="")
    fallback_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=vn_now, onupdate=vn_now
    )
