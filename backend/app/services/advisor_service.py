"""Dịch vụ điều phối sinh tư vấn sự cố bất đồng bộ bằng RAG + Local LLM."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db import (
    IncidentAdviceModel,
    IncidentAdviceRepository,
    IncidentModel,
    IncidentRepository,
    LogRecordModel,
    LogRepository,
    get_session_factory,
    session_scope,
)
from app.db.base import vn_now
from app.ingestion.normalizer import VN_TZ
from app.llm_advisor import (
    AdvisorConfig,
    IncidentContext,
    KnowledgeRetriever,
    LocalAdvisorEngine,
)
from app.schemas import AdvisorCitationOut, AdvisorStatusOut, IncidentAdviceOut

logger = logging.getLogger(__name__)


def _to_vn_dt(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=VN_TZ)
    return value.astimezone(VN_TZ)


def _format_vn_dt(value: datetime) -> str:
    return _to_vn_dt(value).isoformat()


def to_incident_advice_out(
    row: IncidentAdviceModel,
    *,
    cached: bool = False,
) -> IncidentAdviceOut:
    """Chuyển đổi bản ghi `IncidentAdviceModel` sang schema phản hồi API."""
    citations = [
        AdvisorCitationOut(
            chunk_id=str(item.get("chunk_id", "")),
            doc_id=str(item.get("doc_id", "")),
            title=str(item.get("title", "")),
            section_heading=str(item.get("section_heading", "")),
            score=float(item.get("score", 0.0)),
        )
        for item in (row.citations or [])
        if isinstance(item, dict)
    ]
    return IncidentAdviceOut(
        id=row.id,
        incident_id=row.incident_id,
        status=row.status,
        advisor_mode=row.advisor_mode,
        model_name=row.model_name,
        summary=row.summary,
        root_cause_explanation=row.root_cause_explanation,
        recommended_steps=[str(step) for step in (row.recommended_steps or [])],
        citations=citations,
        raw_response=row.raw_response,
        fallback_reason=row.fallback_reason,
        error_message=row.error_message,
        latency_ms=row.latency_ms,
        created_at=_format_vn_dt(row.created_at),
        updated_at=_format_vn_dt(row.updated_at),
        cached=cached,
    )


class IncidentAdvisorService:
    """Điều phối sinh, lưu bộ đệm và cập nhật bất đồng bộ tư vấn khắc phục sự cố."""

    def __init__(
        self,
        *,
        incident_repository: IncidentRepository,
        log_repository: LogRepository,
        advice_repository: IncidentAdviceRepository,
        advisor_engine: LocalAdvisorEngine,
        session_factory: sessionmaker[Session] | None = None,
        pending_stale_seconds: float | None = None,
    ) -> None:
        self.incident_repository = incident_repository
        self.log_repository = log_repository
        self.advice_repository = advice_repository
        self.advisor_engine = advisor_engine
        self._session_factory = session_factory
        self._pending_stale_seconds = (
            pending_stale_seconds
            if pending_stale_seconds is not None
            else max(60.0, float(settings.llm_timeout_seconds) * 2.0)
        )

    def get_status(self) -> AdvisorStatusOut:
        """Lấy trạng thái sẵn sàng của động cơ AI và kho tri thức RAG."""
        status = self.advisor_engine.get_status()
        return AdvisorStatusOut(
            enabled=status.enabled,
            active_mode=status.active_mode,
            model_file=status.model_file,
            model_available=status.model_available,
            runtime_available=status.runtime_available,
            knowledge_documents=status.knowledge_documents,
            knowledge_chunks=status.knowledge_chunks,
            reason=status.reason,
        )

    def get_latest_advice(
        self, session: Session, incident_id: str
    ) -> tuple[bool, IncidentAdviceOut | None]:
        """Kiểm tra tồn tại sự cố và trả về bản tư vấn AI mới nhất nếu có."""
        incident = self.incident_repository.get_by_id(session, incident_id)
        if incident is None:
            return False, None
        row = self.advice_repository.get_latest_for_incident(session, incident.incident_id)
        if row is None:
            return True, None
        return True, to_incident_advice_out(row, cached=True)

    def _collect_representative_logs(
        self,
        session: Session,
        incident: IncidentModel,
        *,
        limit: int = 6,
    ) -> tuple[str, ...]:
        anchor_start = _to_vn_dt(incident.window_start) - timedelta(minutes=2)
        anchor_end = _to_vn_dt(incident.window_end or incident.window_start) + timedelta(
            minutes=2
        )
        rows = self.log_repository.query_logs(
            session,
            start_time=anchor_start,
            end_time=anchor_end,
            limit=200,
        )
        if not rows:
            return ()

        related_services = {
            svc
            for svc in [incident.root_cause_service, *(incident.impacted_services or [])]
            if svc
        }

        def _filter_rows(
            source: list[LogRecordModel],
            *,
            strict_services: bool,
            priority_levels: bool,
        ) -> list[str]:
            picked: list[str] = []
            for row in source:
                if strict_services and related_services and row.service not in related_services:
                    continue
                if priority_levels and row.level not in {"ERROR", "CRITICAL", "WARN"}:
                    continue
                line = f"[{row.service}][{row.level}] {row.sanitized_message}"
                if line not in picked:
                    picked.append(line)
                if len(picked) >= limit:
                    break
            return picked

        selected = _filter_rows(rows, strict_services=True, priority_levels=True)
        if len(selected) < limit:
            for line in _filter_rows(rows, strict_services=False, priority_levels=True):
                if line not in selected:
                    selected.append(line)
                if len(selected) >= limit:
                    break
        if not selected:
            selected = _filter_rows(rows, strict_services=False, priority_levels=False)
        return tuple(selected[:limit])

    def _build_context(
        self, session: Session, incident: IncidentModel
    ) -> IncidentContext:
        rep_logs = self._collect_representative_logs(session, incident)
        return IncidentContext(
            incident_id=incident.incident_id,
            title=incident.title,
            severity=incident.severity,
            error_category=incident.error_category,
            root_cause_service=incident.root_cause_service,
            impacted_services=tuple(incident.impacted_services or ()),
            blast_radius=tuple(incident.blast_radius or ()),
            suspected_cause=incident.suspected_cause,
            runbook_id=incident.runbook_id,
            anomaly_score=incident.anomaly_score,
            window_start=_format_vn_dt(incident.window_start),
            window_end=_format_vn_dt(incident.window_end) if incident.window_end else None,
            representative_logs=rep_logs,
        )

    def enqueue_advice(
        self,
        session: Session,
        incident_id: str,
        *,
        force_refresh: bool = False,
    ) -> tuple[IncidentAdviceOut, int | None, IncidentContext | None] | None:
        """Tạo job tư vấn `PENDING` (hoặc trả kết quả đã cache nếu `force_refresh=False`)."""
        incident = self.incident_repository.get_by_id(session, incident_id)
        if incident is None:
            return None

        if not force_refresh:
            latest = self.advice_repository.get_latest_for_incident(
                session, incident.incident_id
            )
            if latest is not None:
                if latest.status == "COMPLETED":
                    return to_incident_advice_out(latest, cached=True), None, None
                if latest.status == "PENDING":
                    anchor = latest.updated_at or latest.created_at
                    age_seconds = (_to_vn_dt(vn_now()) - _to_vn_dt(anchor)).total_seconds()
                    if age_seconds < self._pending_stale_seconds:
                        return to_incident_advice_out(latest, cached=True), None, None
                    self.advice_repository.mark_failed(
                        session,
                        latest.id,
                        "Tác vụ tư vấn AI trước đó quá hạn hoặc bị gián đoạn; "
                        "hệ thống tự khởi chạy lại.",
                    )

        status_info = self.advisor_engine.get_status()
        planned_model = (
            Path(status_info.model_file).name
            if status_info.active_mode == "local_gguf" and status_info.model_file
            else "structured-rag-v1"
        )
        context = self._build_context(session, incident)
        row = self.advice_repository.create_pending(
            session,
            incident_id=incident.incident_id,
            advisor_mode=status_info.active_mode,
            model_name=planned_model,
        )
        session.commit()
        return to_incident_advice_out(row, cached=False), row.id, context

    def process_advice_job(
        self,
        advice_id: int,
        context: IncidentContext,
        *,
        top_k: int | None = None,
    ) -> None:
        """Chạy RAG + LLM ngoài transaction hiện tại và ghi kết quả vào phiên CSDL mới."""
        factory = self._session_factory or get_session_factory()
        try:
            result = self.advisor_engine.advise(context, top_k=top_k)
            with session_scope(factory) as session:
                self.advice_repository.mark_completed(session, advice_id, result)
        except Exception as exc:
            logger.exception(
                "Lỗi bất đồng bộ khi sinh tư vấn AI (advice_id=%s, incident=%s): %s",
                advice_id,
                context.incident_id,
                exc,
            )
            try:
                with session_scope(factory) as session:
                    self.advice_repository.mark_failed(session, advice_id, str(exc))
            except Exception:
                logger.exception(
                    "Không thể cập nhật trạng thái FAILED cho advice_id=%s", advice_id
                )


@lru_cache(maxsize=1)
def get_knowledge_retriever() -> KnowledgeRetriever:
    """Nạp và lưu đệm chỉ mục RAG cho toàn bộ tài liệu trong `knowledge_base/`."""
    return KnowledgeRetriever(settings.knowledge_base_dir)


@lru_cache(maxsize=1)
def get_advisor_engine() -> LocalAdvisorEngine:
    """Khởi tạo singleton `LocalAdvisorEngine` theo cấu hình nội bộ."""
    config = AdvisorConfig(
        enabled=settings.llm_enabled,
        model_file=settings.llm_model_file,
        n_ctx=settings.llm_n_ctx,
        n_threads=settings.llm_n_threads,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
        timeout_seconds=settings.llm_timeout_seconds,
        top_k_chunks=settings.llm_top_k_chunks,
    )
    return LocalAdvisorEngine(retriever=get_knowledge_retriever(), config=config)


def get_advisor_service() -> IncidentAdvisorService:
    """Dependency cung cấp `IncidentAdvisorService` cho tầng REST API."""
    return IncidentAdvisorService(
        incident_repository=IncidentRepository(),
        log_repository=LogRepository(),
        advice_repository=IncidentAdviceRepository(),
        advisor_engine=get_advisor_engine(),
    )
