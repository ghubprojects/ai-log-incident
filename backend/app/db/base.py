"""Khởi tạo lớp nền SQLAlchemy và các kiểu cột tương thích đa hệ quản trị (PostgreSQL/SQLite)."""

from datetime import UTC, datetime

from sqlalchemy import JSON, BigInteger, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase

# Trên SQLite, BIGINT PRIMARY KEY không tự tăng tự động; ánh xạ về INTEGER khi chạy test cục bộ.
BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")

# Dùng JSONB tối ưu trên PostgreSQL và JSON tiêu chuẩn trên SQLite.
JSON_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def utc_now() -> datetime:
    """Trả về thời điểm hiện tại theo chuẩn UTC."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Lớp cơ sở cho toàn bộ mô hình ORM của hệ thống."""
