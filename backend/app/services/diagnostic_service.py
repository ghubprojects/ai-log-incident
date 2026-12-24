"""Dịch vụ điều phối kiểm tra trạng thái, xử lý nhật ký và khoanh vùng dịch vụ lỗi gốc."""

import logging
from functools import lru_cache

from app.cache import get_window_store
from app.core.config import settings
from app.db import check_database_health
from app.ingestion import LogIngestionPipeline, LogTemplateMiner, default_sanitizer
from app.rca_engine.topology import ServiceDependencyGraph
from app.schemas import (
    HealthResponse,
    LogParseRequest,
    LogParseResponse,
    LogSanitizeRequest,
    LogSanitizeResponse,
    LogTemplateSummary,
    RcaLocalizeRequest,
    RcaLocalizeResponse,
    StorageHealthResponse,
)

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_service_topology_graph() -> ServiceDependencyGraph:
    """Nạp và lưu đệm sơ đồ phụ thuộc dịch vụ chuẩn từ tệp cấu hình YAML."""
    if not settings.service_topology_file.exists():
        raise FileNotFoundError(
            f"Không tìm thấy tệp cấu hình sơ đồ dịch vụ: {settings.service_topology_file}"
        )
    return ServiceDependencyGraph.from_yaml(settings.service_topology_file)


@lru_cache(maxsize=1)
def get_ingestion_pipeline() -> LogIngestionPipeline:
    """Khởi tạo và lưu đệm đường ống xử lý nhật ký kèm Drain3 persistence nội bộ."""
    miner = LogTemplateMiner(state_file=settings.drain_state_file)
    return LogIngestionPipeline(template_miner=miner)


@lru_cache(maxsize=1)
def get_preview_ingestion_pipeline() -> LogIngestionPipeline:
    """Đường ống Drain3 tách riêng trên RAM cho các API preview/diagnostic."""
    return LogIngestionPipeline(template_miner=LogTemplateMiner(state_file=None))


def get_system_health() -> HealthResponse:
    """Trả về thông tin trạng thái hệ thống và danh mục dịch vụ đang giám sát."""
    graph = get_service_topology_graph()
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        offline_mode=settings.offline_mode,
        registered_services=graph.services,
        dependency_count=graph.dependency_count,
    )


def get_storage_health() -> StorageHealthResponse:
    """Kiểm tra trạng thái kết nối tới PostgreSQL và Redis."""
    db_ok, db_detail = check_database_health()
    if not db_ok:
        logger.warning("Kiểm tra kết nối PostgreSQL thất bại: %s", db_detail)
    redis_ok, redis_detail = get_window_store().ping()
    if not redis_ok:
        logger.warning("Kiểm tra kết nối Redis thất bại: %s", redis_detail)
    return StorageHealthResponse(
        database_connected=db_ok,
        database_detail="ok" if db_ok else "unavailable",
        redis_connected=redis_ok,
        redis_detail="ok" if redis_ok else "unavailable",
    )


def sanitize_log_record(payload: LogSanitizeRequest) -> LogSanitizeResponse:
    """Thực thi che mờ dữ liệu nhạy cảm (PII/Secret) trên bản ghi nhật ký thô."""
    result = default_sanitizer.sanitize(payload.raw_message)
    return LogSanitizeResponse(
        service=payload.service.strip(),
        level=payload.level.strip().upper(),
        sanitized_message=result.sanitized_message,
        masked_count=result.masked_count,
    )


def parse_log_record(payload: LogParseRequest) -> LogParseResponse:
    """Thực thi toàn bộ đường ống: che mờ PII, chuẩn hóa cấu trúc và bóc tách mẫu Drain3."""
    pipeline = get_preview_ingestion_pipeline()
    record = pipeline.process(
        service=payload.service,
        raw_message=payload.raw_message,
        level=payload.level,
        timestamp=payload.timestamp,
        trace_id=payload.trace_id,
    )
    return LogParseResponse(
        timestamp=record.timestamp.isoformat(timespec="milliseconds"),
        service=record.service,
        level=record.level,
        trace_id=record.trace_id,
        sanitized_message=record.sanitized_message,
        masked_count=record.masked_count,
        template_id=record.template_id,
        template_pattern=record.template_pattern,
        template_occurrence_count=record.template_occurrence_count,
        template_change_type=record.template_change_type,
        attributes=record.attributes,
    )


def list_mined_templates() -> list[LogTemplateSummary]:
    """Trả về danh mục mẫu nhật ký chuẩn hóa đã học bởi Drain3."""
    pipeline = get_preview_ingestion_pipeline()
    return [
        LogTemplateSummary(
            template_id=tpl.template_id,
            template_pattern=tpl.template_pattern,
            occurrence_count=tpl.occurrence_count,
        )
        for tpl in pipeline.list_templates()
    ]


def localize_root_cause(payload: RcaLocalizeRequest) -> RcaLocalizeResponse:
    """Khoanh vùng dịch vụ gây lỗi gốc và phạm vi ảnh hưởng trên đồ thị phụ thuộc."""
    graph = get_service_topology_graph()
    result = graph.localize(payload.anomalous_services)
    return RcaLocalizeResponse(
        anomalous_services=result.anomalous_services,
        unknown_services=result.unknown_services,
        root_cause_candidates=result.root_cause_candidates,
        root_cause_service=result.root_cause_service,
        impacted_services=result.impacted_services,
        blast_radius=result.blast_radius,
    )
