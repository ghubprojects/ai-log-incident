"""Schemas cho API trạng thái và tư vấn xử lý sự cố bằng AI (LLM + RAG)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AdvisorCitationOut(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    section_heading: str
    score: float


class AdviceGenerateRequest(BaseModel):
    force_refresh: bool = False
    top_k: int | None = Field(default=None, ge=1, le=10)


class IncidentAdviceOut(BaseModel):
    id: int
    incident_id: str
    status: str
    advisor_mode: str
    model_name: str
    summary: str
    root_cause_explanation: str
    recommended_steps: list[str]
    citations: list[AdvisorCitationOut]
    raw_response: str
    fallback_reason: str | None = None
    error_message: str | None = None
    latency_ms: float | None = None
    created_at: str
    updated_at: str
    cached: bool = False


class AdvisorStatusOut(BaseModel):
    enabled: bool
    active_mode: str
    model_file: str | None
    model_available: bool
    runtime_available: bool
    knowledge_documents: int
    knowledge_chunks: int
    reason: str
