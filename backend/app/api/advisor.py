"""REST API kích hoạt và tra cứu tư vấn AI bất đồng bộ cho từng ca sự cố."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.errors import raise_db_http_error
from app.db import get_db_session
from app.schemas import AdviceGenerateRequest, AdvisorStatusOut, IncidentAdviceOut
from app.services.advisor_service import IncidentAdvisorService, get_advisor_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["advisor"])


@router.get("/advisor/status", response_model=AdvisorStatusOut)
def get_advisor_status(
    advisor_service: Annotated[IncidentAdvisorService, Depends(get_advisor_service)],
) -> AdvisorStatusOut:
    """Trả về trạng thái mô hình LLM nội bộ và chỉ mục kho tri thức RAG."""
    return advisor_service.get_status()


@router.post("/incidents/{incident_id}/advise", response_model=IncidentAdviceOut)
def generate_incident_advice(
    incident_id: str,
    response: Response,
    background_tasks: BackgroundTasks,
    session: Annotated[Session, Depends(get_db_session)],
    advisor_service: Annotated[IncidentAdvisorService, Depends(get_advisor_service)],
    payload: AdviceGenerateRequest | None = None,
) -> IncidentAdviceOut:
    """Kích hoạt bất đồng bộ tác vụ RAG + LLM cho hồ sơ sự cố hoặc trả bản đã cache."""
    request = payload or AdviceGenerateRequest()
    try:
        enqueued = advisor_service.enqueue_advice(
            session,
            incident_id,
            force_refresh=request.force_refresh,
        )
    except SQLAlchemyError as exc:
        session.rollback()
        raise_db_http_error(logger, exc, f"khởi tạo tư vấn AI cho sự cố {incident_id}")

    if enqueued is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy ca sự cố {incident_id}.",
        )

    advice_out, advice_id, context = enqueued
    if advice_id is not None and context is not None:
        background_tasks.add_task(
            advisor_service.process_advice_job,
            advice_id,
            context,
            top_k=request.top_k,
        )
        response.status_code = status.HTTP_202_ACCEPTED
    elif advice_out.status == "PENDING":
        response.status_code = status.HTTP_202_ACCEPTED
    else:
        response.status_code = status.HTTP_200_OK
    return advice_out


@router.get("/incidents/{incident_id}/advice", response_model=IncidentAdviceOut)
def get_incident_advice(
    incident_id: str,
    session: Annotated[Session, Depends(get_db_session)],
    advisor_service: Annotated[IncidentAdvisorService, Depends(get_advisor_service)],
) -> IncidentAdviceOut:
    """Lấy kết quả tư vấn AI mới nhất của một ca sự cố."""
    try:
        incident_exists, advice = advisor_service.get_latest_advice(session, incident_id)
    except SQLAlchemyError as exc:
        raise_db_http_error(logger, exc, f"tra cứu tư vấn AI cho sự cố {incident_id}")

    if not incident_exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy ca sự cố {incident_id}.",
        )
    if advice is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Chưa có kết quả tư vấn AI cho ca sự cố {incident_id}.",
        )
    return advice


@router.get("/incidents/{incident_id}/advise/stream")
def stream_incident_advice(
    incident_id: str,
    session: Annotated[Session, Depends(get_db_session)],
    advisor_service: Annotated[IncidentAdvisorService, Depends(get_advisor_service)],
    force_refresh: bool = False,
    top_k: int | None = Query(default=None, ge=1, le=10),
) -> StreamingResponse:
    """Phát luồng SSE kết quả tư vấn AI theo thời gian thực và lưu cache xuống CSDL."""
    try:
        found, stream_iter = advisor_service.stream_advice(
            session,
            incident_id,
            force_refresh=force_refresh,
            top_k=top_k,
        )
    except SQLAlchemyError as exc:
        session.rollback()
        raise_db_http_error(logger, exc, f"khởi tạo stream tư vấn AI cho sự cố {incident_id}")

    if not found or stream_iter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy ca sự cố {incident_id}.",
        )

    def _sse_frames() -> Iterator[str]:
        for event_name, payload in stream_iter:
            serialized = json.dumps(payload, ensure_ascii=False)
            yield f"event: {event_name}\ndata: {serialized}\n\n"

    return StreamingResponse(
        _sse_frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
