"""Tầng truy cập dữ liệu cho hồ sơ ca sự cố (IncidentModel)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import IncidentModel
from app.ingestion.normalizer import VN_TZ

if TYPE_CHECKING:
    from app.rca_engine.localizer import RootCauseAnalysis

VALID_INCIDENT_STATUSES: tuple[str, ...] = ("OPEN", "INVESTIGATING", "RESOLVED")
_ACTIVE_STATUSES: tuple[str, ...] = ("OPEN", "INVESTIGATING")
_SEVERITY_RANK: dict[str, int] = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def _to_vn_dt(value: datetime) -> datetime:
    """Chuẩn hóa datetime (kể cả naive từ SQLite) về aware VN_TZ để so sánh nhất quán."""
    if value.tzinfo is None:
        return value.replace(tzinfo=VN_TZ)
    return value.astimezone(VN_TZ)


def _as_vn_date_prefix(value: datetime) -> str:
    localized = _to_vn_dt(value)
    return f"INC-{localized.strftime('%Y%m%d')}-"


class IncidentRepository:
    """Quản lý tạo mã sự cố, chống trùng lặp ca đang mở và cập nhật vòng đời xử lý."""

    def generate_incident_id(self, session: Session, anchor: datetime) -> str:
        """Sinh mã ca sự cố duy nhất theo định dạng `INC-YYYYMMDD-NNN`."""
        prefix = _as_vn_date_prefix(anchor)
        existing_ids = session.scalars(
            select(IncidentModel.incident_id).where(IncidentModel.incident_id.like(f"{prefix}%"))
        ).all()
        max_seq = 0
        for inc_id in existing_ids:
            tail = inc_id.rsplit("-", 1)[-1]
            if tail.isdigit():
                max_seq = max(max_seq, int(tail))
        return f"{prefix}{max_seq + 1:03d}"

    def find_active_duplicate(
        self,
        session: Session,
        *,
        root_cause_service: str | None,
        error_category: str | None,
        window_start: datetime,
        dedup_window_minutes: int = 15,
    ) -> IncidentModel | None:
        """Tìm ca sự cố đang mở cùng dịch vụ gốc và nhóm lỗi trong khoảng thời gian gần."""
        candidates = session.scalars(
            select(IncidentModel)
            .where(IncidentModel.status.in_(_ACTIVE_STATUSES))
            .where(IncidentModel.root_cause_service == root_cause_service)
            .where(IncidentModel.error_category == error_category)
            .order_by(IncidentModel.window_start.desc())
        ).all()

        target_dt = _to_vn_dt(window_start)
        tolerance = timedelta(minutes=max(1, dedup_window_minutes))
        for row in candidates:
            row_start = _to_vn_dt(row.window_start)
            row_end = _to_vn_dt(row.window_end) if row.window_end is not None else row_start
            if (row_start - tolerance) <= target_dt <= (row_end + tolerance):
                return row
        return None

    def create_or_update_incident(
        self,
        session: Session,
        *,
        analysis: RootCauseAnalysis,
        window_start: datetime,
        window_end: datetime,
        anomaly_score: float,
        dedup_window_minutes: int = 15,
    ) -> tuple[IncidentModel, bool]:
        """Tạo mới hoặc gộp vào ca sự cố đang mở nếu trùng trong cửa sổ chống lặp."""
        existing = self.find_active_duplicate(
            session,
            root_cause_service=analysis.root_cause_service,
            error_category=analysis.error_category,
            window_start=window_start,
            dedup_window_minutes=dedup_window_minutes,
        )
        if existing is not None:
            if existing.window_end is None or (
                _to_vn_dt(window_end) > _to_vn_dt(existing.window_end)
            ):
                existing.window_end = window_end
            if existing.anomaly_score is None or anomaly_score > existing.anomaly_score:
                existing.anomaly_score = round(float(anomaly_score), 4)

            merged_impacted = sorted(
                set(existing.impacted_services or []) | set(analysis.impacted_services)
            )
            merged_blast = sorted(set(existing.blast_radius or []) | set(analysis.blast_radius))
            existing.impacted_services = merged_impacted
            existing.blast_radius = merged_blast

            if _SEVERITY_RANK.get(analysis.severity, 0) > _SEVERITY_RANK.get(existing.severity, 0):
                existing.severity = analysis.severity
            if analysis.runbook_id and not existing.runbook_id:
                existing.runbook_id = analysis.runbook_id
            if analysis.suspected_cause:
                existing.suspected_cause = analysis.suspected_cause

            session.flush()
            return existing, False

        last_exc: IntegrityError | None = None
        for _ in range(5):
            incident_id = self.generate_incident_id(session, window_start)
            row = IncidentModel(
                incident_id=incident_id,
                title=analysis.title,
                status="OPEN",
                severity=analysis.severity,
                error_category=analysis.error_category,
                root_cause_service=analysis.root_cause_service,
                impacted_services=list(analysis.impacted_services),
                blast_radius=list(analysis.blast_radius),
                suspected_cause=analysis.suspected_cause,
                runbook_id=analysis.runbook_id,
                anomaly_score=round(float(anomaly_score), 4),
                window_start=window_start,
                window_end=window_end,
            )
            try:
                with session.begin_nested():
                    session.add(row)
                    session.flush()
                return row, True
            except IntegrityError as exc:
                last_exc = exc

        assert last_exc is not None
        raise last_exc

    def list_incidents(
        self,
        session: Session,
        *,
        status: str | None = None,
        severity: str | None = None,
        root_cause_service: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[IncidentModel]:
        """Liệt kê danh sách ca sự cố theo bộ lọc trạng thái, mức độ và dịch vụ gốc."""
        capped_limit = max(1, min(limit, 500))
        safe_offset = max(0, offset)

        stmt = select(IncidentModel)
        if status:
            stmt = stmt.where(IncidentModel.status == status.strip().upper())
        if severity:
            stmt = stmt.where(IncidentModel.severity == severity.strip().upper())
        if root_cause_service:
            stmt = stmt.where(IncidentModel.root_cause_service == root_cause_service.strip())

        stmt = (
            stmt.order_by(IncidentModel.window_start.desc(), IncidentModel.incident_id.desc())
            .limit(capped_limit)
            .offset(safe_offset)
        )
        return list(session.scalars(stmt).all())

    def get_by_id(self, session: Session, incident_id: str) -> IncidentModel | None:
        """Tra cứu chi tiết một ca sự cố theo mã `INC-YYYYMMDD-NNN`."""
        stmt = select(IncidentModel).where(IncidentModel.incident_id == incident_id.strip())
        return session.scalar(stmt)

    def update_status(
        self,
        session: Session,
        incident_id: str,
        new_status: str,
    ) -> IncidentModel | None:
        """Cập nhật trạng thái xử lý ca sự cố (OPEN -> INVESTIGATING -> RESOLVED)."""
        normalized_status = new_status.strip().upper()
        if normalized_status not in VALID_INCIDENT_STATUSES:
            raise ValueError(f"Trạng thái sự cố không hợp lệ: {new_status}")

        row = self.get_by_id(session, incident_id)
        if row is None:
            return None
        row.status = normalized_status
        session.flush()
        return row
