"""REST API tầng giao tiếp phục vụ kiểm tra trạng thái, xử lý nhật ký và khoanh vùng lỗi gốc."""

from fastapi import APIRouter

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
from app.services.diagnostic_service import (
    get_storage_health,
    get_system_health,
    list_mined_templates,
    localize_root_cause,
    parse_log_record,
    sanitize_log_record,
)

router = APIRouter(prefix="/api/v1", tags=["diagnostics"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    return get_system_health()


@router.get("/system/storage-health", response_model=StorageHealthResponse)
def storage_health_check() -> StorageHealthResponse:
    return get_storage_health()


@router.post("/logs/sanitize-preview", response_model=LogSanitizeResponse)
def preview_log_sanitization(payload: LogSanitizeRequest) -> LogSanitizeResponse:
    return sanitize_log_record(payload)


@router.post("/logs/parse-preview", response_model=LogParseResponse)
def preview_log_parsing(payload: LogParseRequest) -> LogParseResponse:
    return parse_log_record(payload)


@router.get("/logs/templates", response_model=list[LogTemplateSummary])
def get_log_templates() -> list[LogTemplateSummary]:
    return list_mined_templates()


@router.post("/rca/localize-preview", response_model=RcaLocalizeResponse)
def preview_root_cause_localization(payload: RcaLocalizeRequest) -> RcaLocalizeResponse:
    return localize_root_cause(payload)
