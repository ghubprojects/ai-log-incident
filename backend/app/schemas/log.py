"""Schemas cho phân hệ thu thập, làm sạch và bóc tách mẫu bản ghi nhật ký."""

from pydantic import BaseModel, Field


class LogSanitizeRequest(BaseModel):
    service: str = Field(..., min_length=1, examples=["query-service"])
    level: str = Field(default="ERROR", min_length=1, examples=["ERROR"])
    raw_message: str = Field(
        ...,
        min_length=1,
        examples=[
            "Query timeout for citizen_id=001200012345 with token=secret_abc123 after 5000ms"
        ],
    )


class LogSanitizeResponse(BaseModel):
    service: str
    level: str
    sanitized_message: str
    masked_count: int


class LogParseRequest(BaseModel):
    service: str = Field(..., min_length=1, examples=["query-service"])
    level: str = Field(default="INFO", min_length=1, examples=["INFO"])
    raw_message: str = Field(
        ...,
        min_length=1,
        examples=[
            "Record lookup id=001200012345 cache_hit=true latency_ms=24 trace_id=tr-850800"
        ],
    )
    timestamp: str | None = Field(default=None, examples=["2026-12-23T17:45:00+07:00"])
    trace_id: str | None = Field(default=None, examples=["tr-850800"])


class LogParseResponse(BaseModel):
    timestamp: str
    service: str
    level: str
    trace_id: str | None
    sanitized_message: str
    masked_count: int
    template_id: str
    template_pattern: str
    template_occurrence_count: int
    template_change_type: str
    attributes: dict[str, str | int | float | bool]


class LogTemplateSummary(BaseModel):
    template_id: str
    template_pattern: str
    occurrence_count: int
