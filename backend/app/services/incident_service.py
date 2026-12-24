"""Dịch vụ điều phối phân tích sự cố (ML + Temporal Correlation + Multi-Signal RCA)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from functools import lru_cache

from sqlalchemy.orm import Session

from app.core.config import settings
from app.db import (
    AnomalyEventModel,
    AnomalyRepository,
    IncidentAdviceRepository,
    IncidentModel,
    IncidentRepository,
    LogRepository,
)
from app.ingestion.normalizer import VN_TZ
from app.ml_engine import (
    ErrorClassifier,
    HybridAnomalyDetector,
    TemporalEventCorrelator,
    WindowFeatureExtractor,
)
from app.rca_engine import MultiSignalRootCauseLocalizer, RunbookCatalog, RunbookInfo
from app.schemas import (
    AnalysisRunRequest,
    AnalysisRunResponse,
    AnomalyEventOut,
    IncidentDetailOut,
    IncidentSummaryOut,
    RunbookOut,
    TopologyEdgeOut,
    TopologyNodeOut,
    TopologyResponse,
)
from app.services.advisor_service import to_incident_advice_out
from app.services.diagnostic_service import get_service_topology_graph

logger = logging.getLogger(__name__)


def _to_vn_dt(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=VN_TZ)
    return value.astimezone(VN_TZ)


def _format_vn_timestamp(dt: datetime) -> str:
    return _to_vn_dt(dt).isoformat(timespec="milliseconds")


def _to_incident_summary(row: IncidentModel) -> IncidentSummaryOut:
    return IncidentSummaryOut(
        incident_id=row.incident_id,
        title=row.title,
        status=row.status,
        severity=row.severity,
        error_category=row.error_category,
        root_cause_service=row.root_cause_service,
        impacted_services=list(row.impacted_services or []),
        blast_radius=list(row.blast_radius or []),
        suspected_cause=row.suspected_cause,
        runbook_id=row.runbook_id,
        anomaly_score=row.anomaly_score,
        window_start=_format_vn_timestamp(row.window_start),
        window_end=_format_vn_timestamp(row.window_end) if row.window_end else None,
        created_at=_format_vn_timestamp(row.created_at),
        updated_at=_format_vn_timestamp(row.updated_at),
    )


def _to_anomaly_event_out(row: AnomalyEventModel) -> AnomalyEventOut:
    return AnomalyEventOut(
        id=int(row.id),
        service=row.service,
        window_start=_format_vn_timestamp(row.window_start),
        window_end=_format_vn_timestamp(row.window_end),
        anomaly_score=float(row.anomaly_score),
        is_anomaly=bool(row.is_anomaly),
        detector_mode=row.detector_mode,
        reasons=list(row.reasons or []),
        features=dict(row.features or {}),
        incident_id=row.incident_id,
    )


def _to_runbook_out(info: RunbookInfo | None) -> RunbookOut | None:
    if info is None:
        return None
    return RunbookOut(
        runbook_id=info.runbook_id,
        title=info.title,
        file_name=info.file_name,
        summary_steps=list(info.summary_steps),
        content=info.content,
    )


class IncidentAnalysisService:
    """Điều phối phân tích log gần đây, phát hiện bất thường, RCA và lưu ca sự cố."""

    def __init__(
        self,
        *,
        log_repository: LogRepository,
        anomaly_repository: AnomalyRepository,
        incident_repository: IncidentRepository,
        feature_extractor: WindowFeatureExtractor,
        anomaly_detector: HybridAnomalyDetector,
        error_classifier: ErrorClassifier,
        localizer: MultiSignalRootCauseLocalizer,
        advice_repository: IncidentAdviceRepository | None = None,
    ) -> None:
        self.log_repository = log_repository
        self.anomaly_repository = anomaly_repository
        self.incident_repository = incident_repository
        self.advice_repository = advice_repository or IncidentAdviceRepository()
        self.feature_extractor = feature_extractor
        self.anomaly_detector = anomaly_detector
        self.error_classifier = error_classifier
        self.localizer = localizer

    def run_analysis(self, session: Session, request: AnalysisRunRequest) -> AnalysisRunResponse:
        """Chạy quy trình phân tích sự cố toàn tuyến trên dữ liệu nhật ký gần nhất."""
        cutoff = datetime.now(VN_TZ) - timedelta(minutes=request.lookback_minutes)
        logs = self.log_repository.query_logs(
            session,
            start_time=cutoff,
            limit=request.limit,
        )

        if not logs:
            return AnalysisRunResponse(
                logs_analyzed=0,
                logs_truncated=False,
                windows_evaluated=0,
                anomalies_detected=0,
                clusters_formed=0,
                incidents_created=0,
                incidents_updated=0,
                incidents=[],
            )

        logs_truncated = len(logs) >= request.limit
        if logs_truncated:
            logger.warning(
                "Truy vấn phân tích chạm giới hạn %d bản ghi trong %d phút gần nhất; "
                "các bản ghi cũ hơn có thể bị cắt bớt.",
                request.limit,
                request.lookback_minutes,
            )

        template_patterns = self.log_repository.get_template_patterns(
            session, {row.template_id for row in logs}
        )

        windows = self.feature_extractor.extract(logs, window_seconds=request.window_seconds)
        events = self.anomaly_detector.detect(windows)
        anomalies = [ev for ev in events if ev.is_anomaly]

        correlator = TemporalEventCorrelator(
            correlation_window_seconds=request.correlation_window_seconds
        )
        clusters = correlator.correlate(events, only_anomalies=True)

        created_ids: set[str] = set()
        updated_ids: set[str] = set()
        touched_rows: dict[str, IncidentModel] = {}

        for cluster in clusters:
            svc_set = set(cluster.anomalous_services)
            cluster_start = _to_vn_dt(cluster.window_start)
            cluster_end = _to_vn_dt(cluster.window_end)
            cluster_logs = [
                row
                for row in logs
                if row.service in svc_set
                and cluster_start <= _to_vn_dt(row.timestamp) <= cluster_end
            ]

            classification_inputs = [
                {
                    "level": row.level,
                    "service": row.service,
                    "template_pattern": template_patterns.get(row.template_id, ""),
                    "sanitized_message": row.sanitized_message,
                }
                for row in (cluster_logs if cluster_logs else logs)
            ]
            classification = self.error_classifier.classify_logs(classification_inputs)
            analysis = self.localizer.analyze(cluster, classification)

            incident_row, created = self.incident_repository.create_or_update_incident(
                session,
                analysis=analysis,
                window_start=cluster.window_start,
                window_end=cluster.window_end,
                anomaly_score=cluster.max_anomaly_score,
            )

            existing_events = self.anomaly_repository.query_events(
                session,
                incident_id=incident_row.incident_id,
                only_anomalies=False,
                limit=1000,
            )
            existing_keys = {(ev.service, _to_vn_dt(ev.window_start)) for ev in existing_events}
            new_events = [
                ev
                for ev in cluster.events
                if (ev.service, _to_vn_dt(ev.window_start)) not in existing_keys
            ]
            if new_events:
                self.anomaly_repository.save_events(
                    session,
                    new_events,
                    only_anomalies=True,
                    incident_id=incident_row.incident_id,
                )

            if created:
                created_ids.add(incident_row.incident_id)
            elif incident_row.incident_id not in created_ids:
                updated_ids.add(incident_row.incident_id)
            touched_rows[incident_row.incident_id] = incident_row

        session.commit()

        ordered_incidents = sorted(
            touched_rows.values(),
            key=lambda row: (_to_vn_dt(row.window_start), row.incident_id),
            reverse=True,
        )

        return AnalysisRunResponse(
            logs_analyzed=len(logs),
            logs_truncated=logs_truncated,
            windows_evaluated=len(windows),
            anomalies_detected=len(anomalies),
            clusters_formed=len(clusters),
            incidents_created=len(created_ids),
            incidents_updated=len(updated_ids),
            incidents=[_to_incident_summary(row) for row in ordered_incidents],
        )

    def list_incidents(
        self,
        session: Session,
        *,
        status: str | None = None,
        severity: str | None = None,
        root_cause_service: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[IncidentSummaryOut]:
        """Lấy danh sách ca sự cố đã lưu trong CSDL."""
        rows = self.incident_repository.list_incidents(
            session,
            status=status,
            severity=severity,
            root_cause_service=root_cause_service,
            limit=limit,
            offset=offset,
        )
        return [_to_incident_summary(row) for row in rows]

    def get_incident_detail(
        self, session: Session, incident_id: str
    ) -> IncidentDetailOut | None:
        """Lấy chi tiết ca sự cố kèm sự kiện bất thường liên quan và nội dung SOP."""
        row = self.incident_repository.get_by_id(session, incident_id)
        if row is None:
            return None

        events = self.anomaly_repository.query_events(
            session,
            incident_id=row.incident_id,
            only_anomalies=False,
            limit=500,
        )
        runbook = (
            self.localizer.runbook_catalog.get(row.runbook_id) if row.runbook_id else None
        )
        latest_advice = self.advice_repository.get_latest_for_incident(session, row.incident_id)
        summary = _to_incident_summary(row)
        return IncidentDetailOut(
            **summary.model_dump(),
            anomaly_events=[_to_anomaly_event_out(ev) for ev in events],
            runbook=_to_runbook_out(runbook),
            latest_advice=(
                to_incident_advice_out(latest_advice, cached=True)
                if latest_advice is not None
                else None
            ),
        )

    def update_incident_status(
        self, session: Session, incident_id: str, new_status: str
    ) -> IncidentSummaryOut | None:
        """Cập nhật trạng thái xử lý ca sự cố và lưu vào CSDL."""
        row = self.incident_repository.update_status(session, incident_id, new_status)
        if row is None:
            return None
        session.commit()
        return _to_incident_summary(row)

    def get_topology(self) -> TopologyResponse:
        """Trả về cấu trúc đồ thị dịch vụ phục vụ trực quan hóa khoanh vùng lỗi gốc."""
        graph = self.localizer.graph
        return TopologyResponse(
            nodes=[
                TopologyNodeOut(
                    name=node.name,
                    tier=node.tier,
                    description=node.description,
                )
                for node in graph.get_nodes()
            ],
            edges=[
                TopologyEdgeOut(
                    caller=edge.caller,
                    callee=edge.callee,
                    dependency_type=edge.dependency_type,
                )
                for edge in graph.get_edges()
            ],
        )


@lru_cache(maxsize=1)
def get_runbook_catalog() -> RunbookCatalog:
    """Nạp và lưu đệm kho quy trình xử lý sự cố SOP nội bộ."""
    return RunbookCatalog(settings.runbooks_dir)


@lru_cache(maxsize=1)
def get_anomaly_detector() -> HybridAnomalyDetector:
    """Nạp mô hình Isolation Forest cục bộ nếu có, ngược lại dùng chế độ thống kê."""
    if settings.anomaly_model_file.exists():
        return HybridAnomalyDetector.load(settings.anomaly_model_file)
    return HybridAnomalyDetector()


@lru_cache(maxsize=1)
def get_error_classifier() -> ErrorClassifier:
    """Nạp mô hình LightGBM cục bộ nếu có, ngược lại dùng tập luật đặc trưng."""
    if settings.error_classifier_model_file.exists():
        return ErrorClassifier.load(settings.error_classifier_model_file)
    return ErrorClassifier()


def get_incident_service() -> IncidentAnalysisService:
    """Dependency cung cấp IncidentAnalysisService cho tầng API."""
    graph = get_service_topology_graph()
    localizer = MultiSignalRootCauseLocalizer(
        graph=graph,
        runbook_catalog=get_runbook_catalog(),
    )
    return IncidentAnalysisService(
        log_repository=LogRepository(),
        anomaly_repository=AnomalyRepository(),
        incident_repository=IncidentRepository(),
        feature_extractor=WindowFeatureExtractor(),
        anomaly_detector=get_anomaly_detector(),
        error_classifier=get_error_classifier(),
        localizer=localizer,
    )
