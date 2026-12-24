"""Tầng truy cập dữ liệu (Repository) cho dịch vụ, mẫu nhật ký và bản ghi nhật ký."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AnomalyEventModel, LogRecordModel, LogTemplateModel, ServiceModel
from app.ingestion.normalizer import VN_TZ
from app.ingestion.pipeline import ProcessedLogRecord

if TYPE_CHECKING:
    from app.ml_engine.anomaly_detector import AnomalyEvent


def _to_vn_dt(value: datetime) -> datetime:
    """Chuẩn hóa datetime (kể cả naive từ SQLite) về aware VN_TZ để so sánh nhất quán."""
    if value.tzinfo is None:
        return value.replace(tzinfo=VN_TZ)
    return value.astimezone(VN_TZ)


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

    def _upsert_templates(
        self, session: Session, records: Sequence[ProcessedLogRecord]
    ) -> None:
        """Cập nhật hoặc chèn mẫu Drain3 an toàn trước xung đột đồng thời."""
        aggregated: dict[str, dict[str, Any]] = {}
        for rec in records:
            rec_ts = _to_vn_dt(rec.timestamp)
            entry = aggregated.get(rec.template_id)
            if entry is None:
                aggregated[rec.template_id] = {
                    "template_id": rec.template_id,
                    "service": rec.service,
                    "template_pattern": rec.template_pattern,
                    "sample_message": rec.sanitized_message,
                    "occurrence_count": 1,
                    "first_seen_at": rec_ts,
                    "last_seen_at": rec_ts,
                }
            else:
                entry["template_pattern"] = rec.template_pattern
                entry["occurrence_count"] += 1
                if rec_ts < entry["first_seen_at"]:
                    entry["first_seen_at"] = rec_ts
                if rec_ts > entry["last_seen_at"]:
                    entry["last_seen_at"] = rec_ts

        ordered_ids = sorted(aggregated)
        get_bind = getattr(session, "get_bind", None)
        bind = get_bind() if callable(get_bind) else None
        if bind is not None and bind.dialect.name == "postgresql":
            rows = [aggregated[tid] for tid in ordered_ids]
            stmt = pg_insert(LogTemplateModel).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=[LogTemplateModel.template_id],
                set_={
                    "template_pattern": stmt.excluded.template_pattern,
                    "occurrence_count": (
                        LogTemplateModel.occurrence_count + stmt.excluded.occurrence_count
                    ),
                    "last_seen_at": func.greatest(
                        LogTemplateModel.last_seen_at,
                        stmt.excluded.last_seen_at,
                    ),
                },
            )
            session.execute(stmt)
            return

        existing_templates = session.scalars(
            select(LogTemplateModel).where(LogTemplateModel.template_id.in_(ordered_ids))
        ).all()
        template_cache = {tpl.template_id: tpl for tpl in existing_templates}
        missing_ids: list[str] = []

        for tid in ordered_ids:
            entry = aggregated[tid]
            tpl = template_cache.get(tid)
            if tpl is None:
                missing_ids.append(tid)
                continue
            tpl.template_pattern = entry["template_pattern"]
            tpl.occurrence_count += entry["occurrence_count"]
            if entry["last_seen_at"] > _to_vn_dt(tpl.last_seen_at):
                tpl.last_seen_at = entry["last_seen_at"]

        if missing_ids:
            try:
                with session.begin_nested():
                    session.add_all([LogTemplateModel(**aggregated[tid]) for tid in missing_ids])
                    session.flush()
            except IntegrityError:
                for tid in missing_ids:
                    entry = aggregated[tid]
                    try:
                        with session.begin_nested():
                            session.add(LogTemplateModel(**entry))
                            session.flush()
                    except IntegrityError:
                        tpl = session.scalar(
                            select(LogTemplateModel).where(
                                LogTemplateModel.template_id == tid
                            )
                        )
                        if tpl is not None:
                            tpl.template_pattern = entry["template_pattern"]
                            tpl.occurrence_count += entry["occurrence_count"]
                            if entry["last_seen_at"] > _to_vn_dt(tpl.last_seen_at):
                                tpl.last_seen_at = entry["last_seen_at"]
        session.flush()

    def save_processed_batch(
        self, session: Session, records: Sequence[ProcessedLogRecord]
    ) -> list[LogRecordModel]:
        """Lưu theo lô các bản ghi nhật ký đã làm sạch và cập nhật thống kê mẫu Drain3."""
        if not records:
            return []

        self._upsert_templates(session, records)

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

    def _apply_log_filters(
        self,
        stmt: Any,
        *,
        service: str | None = None,
        level: str | None = None,
        trace_id: str | None = None,
        template_id: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> Any:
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
        return stmt

    def count_logs(
        self,
        session: Session,
        *,
        service: str | None = None,
        level: str | None = None,
        trace_id: str | None = None,
        template_id: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> int:
        """Đếm tổng số bản ghi nhật ký khớp bộ lọc (không phụ thuộc phân trang)."""
        stmt = self._apply_log_filters(
            select(func.count()).select_from(LogRecordModel),
            service=service,
            level=level,
            trace_id=trace_id,
            template_id=template_id,
            start_time=start_time,
            end_time=end_time,
        )
        return int(session.scalar(stmt) or 0)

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
        """Truy vấn nhật ký theo bộ lọc đa điều kiện, giới hạn tối đa 20000 dòng."""
        capped_limit = max(1, min(limit, 20000))
        safe_offset = max(0, offset)

        stmt = self._apply_log_filters(
            select(LogRecordModel),
            service=service,
            level=level,
            trace_id=trace_id,
            template_id=template_id,
            start_time=start_time,
            end_time=end_time,
        )
        stmt = (
            stmt.order_by(LogRecordModel.timestamp.desc(), LogRecordModel.id.desc())
            .limit(capped_limit)
            .offset(safe_offset)
        )
        return list(session.scalars(stmt).all())

    def get_template_patterns(
        self, session: Session, template_ids: Iterable[str]
    ) -> dict[str, str]:
        """Ánh xạ danh sách `template_id` sang `template_pattern` chuẩn hóa."""
        unique_ids = sorted({tid.strip() for tid in template_ids if tid and tid.strip()})
        if not unique_ids:
            return {}
        stmt = select(LogTemplateModel.template_id, LogTemplateModel.template_pattern).where(
            LogTemplateModel.template_id.in_(unique_ids)
        )
        return {
            str(template_id): str(template_pattern)
            for template_id, template_pattern in session.execute(stmt).all()
        }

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
