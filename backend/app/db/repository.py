"""Tầng truy cập dữ liệu (Repository) cho dịch vụ, mẫu nhật ký và bản ghi nhật ký."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AnomalyEventModel, LogRecordModel, LogTemplateModel, ServiceModel
from app.ingestion.pipeline import ProcessedLogRecord

if TYPE_CHECKING:
    from app.ml_engine.anomaly_detector import AnomalyEvent


def _as_utc(value: datetime) -> datetime:
    """Chuẩn hóa datetime về aware UTC để so sánh an toàn trên cả PostgreSQL và SQLite."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class ServiceRepository:
    """Thao tác đồng bộ và truy vấn danh mục dịch vụ trong bảng `services`."""

    def sync_from_topology(self, session: Session, topology_path: Path) -> int:
        """Đồng bộ danh mục dịch vụ từ tệp YAML chuẩn vào bảng `services` (idempotent)."""
        with topology_path.open("r", encoding="utf-8") as fp:
            raw = yaml.safe_load(fp) or {}

        items = raw.get("services", [])
        if not items:
            return 0

        names = [str(item["name"]) for item in items if item.get("name")]
        existing_rows = session.scalars(
            select(ServiceModel).where(ServiceModel.name.in_(names))
        ).all()
        existing_map = {row.name: row for row in existing_rows}

        synced_count = 0
        for item in items:
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            tier = str(item.get("tier", "application"))
            description = str(item.get("description", ""))
            existing = existing_map.get(name)
            if existing is None:
                session.add(
                    ServiceModel(
                        name=name,
                        tier=tier,
                        description=description,
                    )
                )
            else:
                existing.tier = tier
                existing.description = description
            synced_count += 1

        session.flush()
        return synced_count

    def list_all(self, session: Session) -> list[ServiceModel]:
        """Lấy toàn bộ danh mục dịch vụ sắp xếp theo tên."""
        stmt = select(ServiceModel).order_by(ServiceModel.name.asc())
        return list(session.scalars(stmt).all())


class LogRepository:
    """Thao tác lưu trữ và truy vấn nhật ký đã làm sạch PII cùng mẫu Drain3."""

    def save_processed_record(
        self, session: Session, record: ProcessedLogRecord
    ) -> LogRecordModel:
        """Lưu một bản ghi nhật ký đã xử lý vào CSDL."""
        return self.save_processed_batch(session, [record])[0]

    def save_processed_batch(
        self, session: Session, records: Sequence[ProcessedLogRecord]
    ) -> list[LogRecordModel]:
        """Lưu theo lô các bản ghi nhật ký đã làm sạch và cập nhật thống kê mẫu Drain3."""
        if not records:
            return []

        template_ids = {rec.template_id for rec in records}
        existing_templates = session.scalars(
            select(LogTemplateModel).where(LogTemplateModel.template_id.in_(template_ids))
        ).all()
        template_cache: dict[str, LogTemplateModel] = {
            tpl.template_id: tpl for tpl in existing_templates
        }

        for rec in records:
            tpl = template_cache.get(rec.template_id)
            if tpl is None:
                tpl = LogTemplateModel(
                    template_id=rec.template_id,
                    service=rec.service,
                    template_pattern=rec.template_pattern,
                    sample_message=rec.sanitized_message,
                    occurrence_count=1,
                    first_seen_at=rec.timestamp,
                    last_seen_at=rec.timestamp,
                )
                session.add(tpl)
                template_cache[rec.template_id] = tpl
            else:
                tpl.template_pattern = rec.template_pattern
                tpl.occurrence_count += 1
                if _as_utc(rec.timestamp) > _as_utc(tpl.last_seen_at):
                    tpl.last_seen_at = rec.timestamp

        session.flush()

        orm_records = [
            LogRecordModel(
                timestamp=rec.timestamp,
                service=rec.service,
                level=rec.level,
                trace_id=rec.trace_id,
                sanitized_message=rec.sanitized_message,
                masked_count=rec.masked_count,
                template_id=rec.template_id,
                attributes=dict(rec.attributes),
            )
            for rec in records
        ]
        session.add_all(orm_records)
        session.flush()
        return orm_records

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
        limit: int = 100,
        offset: int = 0,
    ) -> list[LogRecordModel]:
        """Truy vấn nhật ký theo bộ lọc đa điều kiện, giới hạn tối đa 1000 dòng."""
        capped_limit = max(1, min(limit, 1000))
        safe_offset = max(0, offset)

        stmt = select(LogRecordModel)
        if service:
            stmt = stmt.where(LogRecordModel.service == service.strip())
        if level:
            stmt = stmt.where(LogRecordModel.level == level.strip().upper())
        if trace_id:
            stmt = stmt.where(LogRecordModel.trace_id == trace_id.strip())
        if template_id:
            stmt = stmt.where(LogRecordModel.template_id == template_id.strip())
        if start_time is not None:
            stmt = stmt.where(LogRecordModel.timestamp >= start_time)
        if end_time is not None:
            stmt = stmt.where(LogRecordModel.timestamp <= end_time)

        stmt = (
            stmt.order_by(LogRecordModel.timestamp.desc(), LogRecordModel.id.desc())
            .limit(capped_limit)
            .offset(safe_offset)
        )
        return list(session.scalars(stmt).all())

    def list_templates(
        self,
        session: Session,
        *,
        service: str | None = None,
        limit: int = 100,
    ) -> list[LogTemplateModel]:
        """Liệt kê các mẫu nhật ký theo tần suất xuất hiện giảm dần."""
        capped_limit = max(1, min(limit, 1000))
        stmt = select(LogTemplateModel)
        if service:
            stmt = stmt.where(LogTemplateModel.service == service.strip())
        stmt = stmt.order_by(
            LogTemplateModel.occurrence_count.desc(),
            LogTemplateModel.template_id.asc(),
        ).limit(capped_limit)
        return list(session.scalars(stmt).all())


class AnomalyRepository:
    """Thao tác lưu trữ và truy vấn sự kiện bất thường trong bảng `anomaly_events`."""

    def save_events(
        self,
        session: Session,
        events: Sequence[AnomalyEvent],
        *,
        only_anomalies: bool = True,
        incident_id: str | None = None,
    ) -> list[AnomalyEventModel]:
        """Lưu danh sách AnomalyEvent xuống CSDL."""
        selected = [ev for ev in events if ev.is_anomaly] if only_anomalies else list(events)
        if not selected:
            return []

        rows = [
            AnomalyEventModel(
                service=ev.service,
                window_start=ev.window_start,
                window_end=ev.window_end,
                anomaly_score=ev.anomaly_score,
                is_anomaly=ev.is_anomaly,
                detector_mode=ev.detector_mode,
                reasons=list(ev.reasons),
                features=ev.features.to_dict(),
                incident_id=incident_id,
            )
            for ev in selected
        ]
        session.add_all(rows)
        session.flush()
        return rows

    def query_events(
        self,
        session: Session,
        *,
        service: str | None = None,
        only_anomalies: bool = True,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        incident_id: str | None = None,
        limit: int = 100,
    ) -> list[AnomalyEventModel]:
        """Truy vấn các sự kiện bất thường theo dịch vụ, khoảng thời gian hoặc mã sự cố."""
        capped_limit = max(1, min(limit, 1000))
        stmt = select(AnomalyEventModel)
        if service:
            stmt = stmt.where(AnomalyEventModel.service == service.strip())
        if only_anomalies:
            stmt = stmt.where(AnomalyEventModel.is_anomaly.is_(True))
        if start_time is not None:
            stmt = stmt.where(AnomalyEventModel.window_start >= start_time)
        if end_time is not None:
            stmt = stmt.where(AnomalyEventModel.window_start <= end_time)
        if incident_id:
            stmt = stmt.where(AnomalyEventModel.incident_id == incident_id.strip())

        stmt = stmt.order_by(
            AnomalyEventModel.window_start.desc(),
            AnomalyEventModel.id.desc(),
        ).limit(capped_limit)
        return list(session.scalars(stmt).all())
