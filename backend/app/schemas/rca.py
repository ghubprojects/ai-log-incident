"""Schemas cho phân hệ khoanh vùng dịch vụ gây lỗi gốc (Root-Cause Localization)."""

from pydantic import BaseModel, Field


class RcaLocalizeRequest(BaseModel):
    anomalous_services: list[str] = Field(
        ...,
        examples=[["api-gateway", "query-service", "core-database"]],
    )


class RcaLocalizeResponse(BaseModel):
    anomalous_services: list[str]
    unknown_services: list[str]
    root_cause_candidates: list[str]
    root_cause_service: str | None
    impacted_services: list[str]
    blast_radius: list[str]
