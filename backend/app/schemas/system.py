"""Schemas cho kiểm tra trạng thái vận hành hệ thống."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    app_name: str
    offline_mode: bool
    registered_services: list[str]
    dependency_count: int
