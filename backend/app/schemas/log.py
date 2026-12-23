"""Schemas cho phân hệ thu thập và làm sạch bản ghi nhật ký (LogRecord & LogSanitizer)."""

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
