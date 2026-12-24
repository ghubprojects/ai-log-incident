"""Khởi tạo lớp nền SQLAlchemy và các kiểu cột tương thích đa hệ quản trị (PostgreSQL/SQLite)."""

from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import JSON, BigInteger, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase

# Trên SQLite, BIGINT PRIMARY KEY không tự tăng tự động; ánh xạ về INTEGER khi chạy test cục bộ.
BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")

# Dùng JSONB tối ưu trên PostgreSQL và JSON tiêu chuẩn trên SQLite.
JSON_COMPAT = JSON().with_variant(JSONB(), "postgresql")

VN_TZ = timezone(timedelta(hours=7))


def utc_now() -> datetime:
    """Trả về thời điểm hiện tại theo chuẩn UTC."""
    return datetime.now(UTC)


def vn_now() -> datetime:
    """Trả về thời điểm hiện tại theo múi giờ Việt Nam (UTC+7)."""
    return datetime.now(VN_TZ)


class Base(DeclarativeBase):
    """Lớp cơ sở cho toàn bộ mô hình ORM của hệ thống."""
