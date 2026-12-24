"""Tầng truy cập dữ liệu cho kết quả tư vấn AI sự cố (IncidentAdviceModel)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import vn_now
from app.db.models import IncidentAdviceModel

if TYPE_CHECKING:
    from app.llm_advisor.engine import IncidentAdviceResult


class IncidentAdviceRepository:
    """Quản lý lưu trữ, cập nhật trạng thái bất đồng bộ và truy vấn kết quả tư vấn AI."""

    def create_pending(
        self,
        session: Session,
        *,
        incident_id: str,
        advisor_mode: str,
        model_name: str,
    ) -> IncidentAdviceModel:
        """Tạo bản ghi chờ xử lý bất đồng bộ (`PENDING`) cho một ca sự cố."""
        row = IncidentAdviceModel(
            incident_id=incident_id,
            status="PENDING",
            advisor_mode=advisor_mode,
            model_name=model_name,
            summary="",
            root_cause_explanation="",
            recommended_steps=[],
            citations=[],
            raw_response="",
        )
        session.add(row)
        session.flush()
        return row

    def mark_completed(
        self,
        session: Session,
        advice_id: int,
        result: IncidentAdviceResult,
    ) -> IncidentAdviceModel | None:
        """Cập nhật kết quả tư vấn đã hoàn tất (`COMPLETED`) và trích dẫn SOP."""
        row = self.get_by_id(session, advice_id)
        if row is None:
            return None

        row.status = "COMPLETED"
        row.advisor_mode = result.advisor_mode
        row.model_name = result.model_name
        row.summary = result.summary
        row.root_cause_explanation = result.root_cause_explanation
        row.recommended_steps = list(result.recommended_steps)
        row.citations = [
            {
                "chunk_id": cit.chunk_id,
                "doc_id": cit.doc_id,
                "title": cit.title,
                "section_heading": cit.section_heading,
                "score": cit.score,
            }
            for cit in result.citations
        ]
        row.raw_response = result.raw_response
        row.fallback_reason = result.fallback_reason
        row.error_message = None
        row.latency_ms = result.latency_ms
        row.updated_at = vn_now()
        session.flush()
        return row

    def mark_failed(
        self,
        session: Session,
        advice_id: int,
        error_message: str,
    ) -> IncidentAdviceModel | None:
        """Đánh dấu tác vụ sinh tư vấn thất bại (`FAILED`) kèm mô tả lỗi ngắn."""
        row = self.get_by_id(session, advice_id)
        if row is None:
            return None
        row.status = "FAILED"
        row.error_message = error_message[:500]
        row.updated_at = vn_now()
        session.flush()
        return row

    def get_by_id(self, session: Session, advice_id: int) -> IncidentAdviceModel | None:
        """Lấy bản ghi tư vấn theo khóa chính."""
        return session.scalar(
            select(IncidentAdviceModel).where(IncidentAdviceModel.id == advice_id)
        )

    def get_latest_for_incident(
        self, session: Session, incident_id: str
    ) -> IncidentAdviceModel | None:
        """Lấy bản ghi tư vấn mới nhất của một ca sự cố."""
        return session.scalar(
            select(IncidentAdviceModel)
            .where(IncidentAdviceModel.incident_id == incident_id.strip())
            .order_by(IncidentAdviceModel.id.desc())
            .limit(1)
        )
