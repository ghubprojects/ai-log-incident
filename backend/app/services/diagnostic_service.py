"""Dịch vụ điều phối kiểm tra trạng thái, làm sạch nhật ký và khoanh vùng dịch vụ lỗi gốc."""

from functools import lru_cache

from app.core.config import settings
from app.ingestion.sanitizer import default_sanitizer
from app.rca_engine.topology import ServiceDependencyGraph
from app.schemas import (
    HealthResponse,
    LogSanitizeRequest,
    LogSanitizeResponse,
    RcaLocalizeRequest,
    RcaLocalizeResponse,
)


@lru_cache(maxsize=1)
def get_service_topology_graph() -> ServiceDependencyGraph:
    """Nạp và lưu đệm sơ đồ phụ thuộc dịch vụ chuẩn từ tệp cấu hình YAML."""
    if not settings.service_topology_file.exists():
        raise FileNotFoundError(
            f"Không tìm thấy tệp cấu hình sơ đồ dịch vụ: {settings.service_topology_file}"
        )
    return ServiceDependencyGraph.from_yaml(settings.service_topology_file)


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


def sanitize_log_record(payload: LogSanitizeRequest) -> LogSanitizeResponse:
    """Thực thi che mờ dữ liệu nhạy cảm (PII/Secret) trên bản ghi nhật ký thô."""
    result = default_sanitizer.sanitize(payload.raw_message)
    return LogSanitizeResponse(
        service=payload.service.strip(),
        level=payload.level.strip().upper(),
        sanitized_message=result.sanitized_message,
        masked_count=result.masked_count,
    )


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
