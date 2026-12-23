"""REST API tầng giao tiếp phục vụ kiểm tra trạng thái, làm sạch nhật ký và khoanh vùng lỗi gốc."""

from fastapi import APIRouter

from app.schemas import (
    HealthResponse,
    LogSanitizeRequest,
    LogSanitizeResponse,
    RcaLocalizeRequest,
    RcaLocalizeResponse,
)
from app.services.diagnostic_service import (
    get_system_health,
    localize_root_cause,
    sanitize_log_record,
)

router = APIRouter(prefix="/api/v1", tags=["diagnostics"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    return get_system_health()


@router.post("/logs/sanitize-preview", response_model=LogSanitizeResponse)
def preview_log_sanitization(payload: LogSanitizeRequest) -> LogSanitizeResponse:
    return sanitize_log_record(payload)


@router.post("/rca/localize-preview", response_model=RcaLocalizeResponse)
def preview_root_cause_localization(payload: RcaLocalizeRequest) -> RcaLocalizeResponse:
    return localize_root_cause(payload)
