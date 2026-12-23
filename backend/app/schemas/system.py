"""Schemas cho kiểm tra trạng thái vận hành hệ thống và hạ tầng lưu trữ."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    app_name: str
    offline_mode: bool
    registered_services: list[str]
    dependency_count: int


class StorageHealthResponse(BaseModel):
    database_connected: bool
    database_detail: str
    redis_connected: bool
    redis_detail: str
