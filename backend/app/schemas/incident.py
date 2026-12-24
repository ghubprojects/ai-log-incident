"""Schemas cho phân hệ phân tích bất thường, khoanh vùng lỗi gốc (RCA) và quản lý sự cố."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.advisor import IncidentAdviceOut


class AnalysisRunRequest(BaseModel):
    lookback_minutes: int = Field(default=60, ge=1, le=1440)
    window_seconds: int = Field(default=60, ge=10, le=3600)
    correlation_window_seconds: int = Field(default=120, ge=10, le=1800)
    limit: int = Field(default=5000, ge=10, le=20000)


class AnomalyEventOut(BaseModel):
    id: int
    service: str
    window_start: str
    window_end: str
    anomaly_score: float
    is_anomaly: bool
    detector_mode: str
    reasons: list[str]
    features: dict[str, Any]
    incident_id: str | None


class RunbookOut(BaseModel):
    runbook_id: str
    title: str
    file_name: str
    summary_steps: list[str]
    content: str


class IncidentSummaryOut(BaseModel):
    incident_id: str
    title: str
    status: str
    severity: str
    error_category: str | None
    root_cause_service: str | None
    impacted_services: list[str]
    blast_radius: list[str]
    suspected_cause: str | None
    runbook_id: str | None
    anomaly_score: float | None
    window_start: str
    window_end: str | None
    created_at: str
    updated_at: str


class IncidentDetailOut(IncidentSummaryOut):
    anomaly_events: list[AnomalyEventOut]
    runbook: RunbookOut | None = None
    latest_advice: IncidentAdviceOut | None = None


class IncidentStatusUpdateRequest(BaseModel):
    status: Literal["OPEN", "INVESTIGATING", "RESOLVED"]


class AnalysisRunResponse(BaseModel):
    logs_analyzed: int
    logs_truncated: bool = False
    windows_evaluated: int
    anomalies_detected: int
    clusters_formed: int
    incidents_created: int
    incidents_updated: int
    incidents: list[IncidentSummaryOut]


class TopologyNodeOut(BaseModel):
    name: str
    tier: str
    description: str


class TopologyEdgeOut(BaseModel):
    caller: str
    callee: str
    dependency_type: str


class TopologyResponse(BaseModel):
    nodes: list[TopologyNodeOut]
    edges: list[TopologyEdgeOut]
