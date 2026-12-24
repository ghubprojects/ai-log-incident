"""REST API phân tích sự cố tự động, quản lý hồ sơ sự cố và sơ đồ phụ thuộc dịch vụ."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import get_db_session
from app.schemas import (
    AnalysisRunRequest,
    AnalysisRunResponse,
    IncidentDetailOut,
    IncidentStatusUpdateRequest,
    IncidentSummaryOut,
    TopologyResponse,
)
from app.services.incident_service import IncidentAnalysisService, get_incident_service

router = APIRouter(prefix="/api/v1", tags=["incidents"])

_DB_UNAVAILABLE_DETAIL = "Cơ sở dữ liệu hiện không khả dụng. Vui lòng kiểm tra PostgreSQL."


@router.post("/analysis/run", response_model=AnalysisRunResponse)
def run_incident_analysis(
    session: Annotated[Session, Depends(get_db_session)],
    incident_service: Annotated[IncidentAnalysisService, Depends(get_incident_service)],
    payload: AnalysisRunRequest | None = None,
) -> AnalysisRunResponse:
    request = payload or AnalysisRunRequest()
    try:
        return incident_service.run_analysis(session, request)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc


@router.get("/incidents", response_model=list[IncidentSummaryOut])
def list_incidents(
    session: Annotated[Session, Depends(get_db_session)],
    incident_service: Annotated[IncidentAnalysisService, Depends(get_incident_service)],
    incident_status: str | None = Query(default=None, alias="status"),
    severity: str | None = None,
    root_cause_service: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[IncidentSummaryOut]:
    try:
        return incident_service.list_incidents(
            session,
            status=incident_status,
            severity=severity,
            root_cause_service=root_cause_service,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc


@router.get("/incidents/{incident_id}", response_model=IncidentDetailOut)
def get_incident_detail(
    incident_id: str,
    session: Annotated[Session, Depends(get_db_session)],
    incident_service: Annotated[IncidentAnalysisService, Depends(get_incident_service)],
) -> IncidentDetailOut:
    try:
        detail = incident_service.get_incident_detail(session, incident_id)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy ca sự cố {incident_id}.",
        )
    return detail


@router.patch("/incidents/{incident_id}/status", response_model=IncidentSummaryOut)
def update_incident_status(
    incident_id: str,
    payload: IncidentStatusUpdateRequest,
    session: Annotated[Session, Depends(get_db_session)],
    incident_service: Annotated[IncidentAnalysisService, Depends(get_incident_service)],
) -> IncidentSummaryOut:
    try:
        updated = incident_service.update_incident_status(session, incident_id, payload.status)
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy ca sự cố {incident_id}.",
        )
    return updated


@router.get("/topology", response_model=TopologyResponse)
def get_service_topology(
    incident_service: Annotated[IncidentAnalysisService, Depends(get_incident_service)],
) -> TopologyResponse:
    return incident_service.get_topology()
