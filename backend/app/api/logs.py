"""REST API thu thập nhật ký theo lô, tra cứu tập trung và thống kê cửa sổ thời gian thực."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import get_db_session
from app.schemas import (
    LogIngestBatchRequest,
    LogIngestBatchResponse,
    LogQueryResponse,
    StoredTemplateOut,
    WindowMetricsResponse,
)
from app.services.log_service import LogIngestionService, get_log_service

router = APIRouter(prefix="/api/v1", tags=["logs"])

_DB_UNAVAILABLE_DETAIL = "Cơ sở dữ liệu hiện không khả dụng. Vui lòng kiểm tra PostgreSQL."
_REDIS_UNAVAILABLE_DETAIL = "Bộ đệm Redis hiện không khả dụng."


@router.post(
    "/logs/ingest",
    status_code=status.HTTP_201_CREATED,
    response_model=LogIngestBatchResponse,
)
def ingest_log_batch(
    payload: LogIngestBatchRequest,
    session: Annotated[Session, Depends(get_db_session)],
    service: Annotated[LogIngestionService, Depends(get_log_service)],
) -> LogIngestBatchResponse:
    try:
        return service.ingest_batch(session, payload)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc


@router.get("/logs", response_model=LogQueryResponse)
def list_logs(
    session: Annotated[Session, Depends(get_db_session)],
    log_service: Annotated[LogIngestionService, Depends(get_log_service)],
    service_name: str | None = Query(default=None, alias="service"),
    level: str | None = None,
    trace_id: str | None = None,
    template_id: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> LogQueryResponse:
    try:
        return log_service.query_logs(
            session,
            service=service_name,
            level=level,
            trace_id=trace_id,
            template_id=template_id,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc


@router.get("/templates", response_model=list[StoredTemplateOut])
def list_stored_templates(
    session: Annotated[Session, Depends(get_db_session)],
    log_service: Annotated[LogIngestionService, Depends(get_log_service)],
    service_name: str | None = Query(default=None, alias="service"),
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[StoredTemplateOut]:
    try:
        return log_service.list_templates(session, service=service_name, limit=limit)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc


@router.get("/metrics/window", response_model=WindowMetricsResponse)
def get_window_metrics(
    log_service: Annotated[LogIngestionService, Depends(get_log_service)],
    service_name: str = Query(..., min_length=1, alias="service"),
    window_minutes: int = Query(default=5, ge=1, le=120),
) -> WindowMetricsResponse:
    try:
        return log_service.get_window_metrics(
            service_name, window_minutes=window_minutes
        )
    except (RedisError, ConnectionError, TimeoutError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_REDIS_UNAVAILABLE_DETAIL,
        ) from exc
