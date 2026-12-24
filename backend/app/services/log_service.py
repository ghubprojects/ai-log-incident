"""Tầng dịch vụ điều phối thu thập nhật ký theo lô, lưu trữ PostgreSQL và bộ đệm Redis."""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.cache import SlidingWindowStore, get_window_store
from app.db import LogRecordModel, LogRepository, LogTemplateModel
from app.ingestion import LogIngestionPipeline
from app.ingestion.normalizer import VN_TZ
from app.schemas import (
    LogIngestBatchRequest,
    LogIngestBatchResponse,
    LogQueryResponse,
    LogRecordOut,
    StoredTemplateOut,
    WindowMetricsResponse,
)
from app.services.diagnostic_service import get_ingestion_pipeline

logger = logging.getLogger(__name__)


def _format_vn_timestamp(dt: datetime) -> str:
    """Chuẩn hóa timestamp đọc từ CSDL về múi giờ Việt Nam (UTC+7) dạng ISO-8601."""
    if dt.tzinfo is None:
        localized = dt.replace(tzinfo=VN_TZ)
    else:
        localized = dt.astimezone(VN_TZ)
    return localized.isoformat(timespec="milliseconds")


def _to_log_record_out(row: LogRecordModel) -> LogRecordOut:
    return LogRecordOut(
        id=int(row.id),
        timestamp=_format_vn_timestamp(row.timestamp),
        service=row.service,
        level=row.level,
        trace_id=row.trace_id,
        sanitized_message=row.sanitized_message,
        masked_count=int(row.masked_count),
        template_id=row.template_id,
        attributes=dict(row.attributes or {}),
    )


def _to_stored_template_out(row: LogTemplateModel) -> StoredTemplateOut:
    return StoredTemplateOut(
        template_id=row.template_id,
        service=row.service,
        template_pattern=row.template_pattern,
        sample_message=row.sample_message,
        occurrence_count=int(row.occurrence_count),
        first_seen_at=_format_vn_timestamp(row.first_seen_at),
        last_seen_at=_format_vn_timestamp(row.last_seen_at),
    )


class LogIngestionService:
    """Điều phối khép kín: Sanitize -> Normalize -> Drain3 -> PostgreSQL -> Redis."""

    def __init__(
        self,
        *,
        pipeline: LogIngestionPipeline,
        log_repository: LogRepository,
        window_store: SlidingWindowStore,
    ) -> None:
        self.pipeline = pipeline
        self.log_repository = log_repository
        self.window_store = window_store

    def ingest_batch(
        self, session: Session, payload: LogIngestBatchRequest
    ) -> LogIngestBatchResponse:
        """Thu thập lô nhật ký, che mờ PII, trích xuất mẫu Drain3, lưu CSDL và đệm Redis."""
        raw_items = [
            {
                "service": item.service,
                "level": item.level,
                "raw_message": item.raw_message,
                "timestamp": item.timestamp,
                "trace_id": item.trace_id,
            }
            for item in payload.records
        ]
        processed = self.pipeline.process_batch(raw_items)

        saved_rows = self.log_repository.save_processed_batch(session, processed)
        session.commit()

        try:
            self.pipeline.template_miner.save_snapshot(
                reason="ingest_batch",
                min_interval_seconds=10.0,
            )
        except Exception as exc:
            logger.warning("Không thể lưu snapshot Drain3 cục bộ: %s", exc)

        window_updated = True
        try:
            self.window_store.record_batch(processed)
        except Exception as exc:
            logger.warning("Không thể cập nhật bộ đệm cửa sổ trượt Redis: %s", exc)
            window_updated = False

        record_outs = [_to_log_record_out(row) for row in saved_rows]
        masked_total = sum(rec.masked_count for rec in processed)
        unique_templates = len({rec.template_id for rec in processed})

        return LogIngestBatchResponse(
            ingested_count=len(record_outs),
            masked_total=masked_total,
            unique_templates=unique_templates,
            window_updated=window_updated,
            records=record_outs,
        )

    def query_logs(
        self,
        session: Session,
        *,
        service: str | None = None,
        level: str | None = None,
        trace_id: str | None = None,
        template_id: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> LogQueryResponse:
        """Truy vấn danh sách nhật ký đã làm sạch từ CSDL tập trung."""
        rows = self.log_repository.query_logs(
            session,
            service=service,
            level=level,
            trace_id=trace_id,
            template_id=template_id,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
            offset=offset,
        )
        total_count = self.log_repository.count_logs(
            session,
            service=service,
            level=level,
            trace_id=trace_id,
            template_id=template_id,
            start_time=start_time,
            end_time=end_time,
        )
        items = [_to_log_record_out(row) for row in rows]
        return LogQueryResponse(
            total_returned=len(items),
            total_count=total_count,
            limit=limit,
            offset=offset,
            items=items,
        )

    def list_templates(
        self,
        session: Session,
        *,
        service: str | None = None,
        limit: int = 100,
    ) -> list[StoredTemplateOut]:
        """Liệt kê các mẫu nhật ký chuẩn hóa đã lưu trong CSDL."""
        rows = self.log_repository.list_templates(session, service=service, limit=limit)
        return [_to_stored_template_out(row) for row in rows]

    def get_window_metrics(
        self, service: str, *, window_minutes: int = 5
    ) -> WindowMetricsResponse:
        """Lấy thống kê tần suất và tỷ lệ lỗi trong cửa sổ trượt gần nhất từ Redis."""
        metrics = self.window_store.get_service_metrics(
            service, window_minutes=window_minutes
        )
        return WindowMetricsResponse(
            service=metrics.service,
            window_minutes=metrics.window_minutes,
            total_count=metrics.total_count,
            level_counts=metrics.level_counts,
            template_counts=metrics.template_counts,
            error_rate=metrics.error_rate,
        )


def get_log_service() -> LogIngestionService:
    """Dependency cung cấp LogIngestionService cho các route thu thập và tra cứu."""
    return LogIngestionService(
        pipeline=get_ingestion_pipeline(),
        log_repository=LogRepository(),
        window_store=get_window_store(),
    )
