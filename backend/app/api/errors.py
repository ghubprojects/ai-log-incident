"""Tiện ích chuẩn hóa xử lý và phân loại ngoại lệ SQLAlchemy ở tầng REST API."""

from __future__ import annotations

import logging
from typing import NoReturn

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError

_DB_UNAVAILABLE_DETAIL = "Cơ sở dữ liệu hiện không khả dụng. Vui lòng kiểm tra PostgreSQL."
_DB_CONFLICT_DETAIL = "Xung đột dữ liệu hoặc vi phạm ràng buộc trong cơ sở dữ liệu."
_DB_INTERNAL_DETAIL = "Lỗi xử lý cơ sở dữ liệu nội bộ."


def raise_db_http_error(
    logger: logging.Logger,
    exc: SQLAlchemyError,
    action: str,
) -> NoReturn:
    """Ghi nhật ký ngoại lệ và ánh xạ đúng mã trạng thái HTTP (503 / 409 / 500)."""
    logger.exception("Lỗi CSDL khi %s: %s", action, exc)
    if isinstance(exc, OperationalError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_DB_UNAVAILABLE_DETAIL,
        ) from exc
    if isinstance(exc, IntegrityError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_DB_CONFLICT_DETAIL,
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=_DB_INTERNAL_DETAIL,
    ) from exc
