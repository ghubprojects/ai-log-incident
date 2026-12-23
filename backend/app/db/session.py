"""Quản lý Engine, SessionFactory và kiểm tra sức khỏe kết nối Cơ sở dữ liệu."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def create_db_engine(database_url: str | None = None) -> Engine:
    """Khởi tạo SQLAlchemy Engine phù hợp cho PostgreSQL hoặc SQLite cục bộ."""
    url = database_url or settings.database_url
    if url.startswith("sqlite"):
        return create_engine(
            url,
            connect_args={"check_same_thread": False},
            future=True,
        )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        connect_args={"connect_timeout": 2},
        future=True,
    )


def get_engine() -> Engine:
    """Lấy singleton Engine hiện hành (khởi tạo lười khi cần kết nối)."""
    global _engine
    if _engine is None:
        _engine = create_db_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Lấy singleton sessionmaker gắn với Engine hiện hành."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_db_engine() -> None:
    """Đóng Engine hiện tại và đặt lại singleton (hữu ích khi đổi cấu hình/test)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db_session() -> Iterator[Session]:
    """Dependency cung cấp phiên làm việc CSDL cho FastAPI routes."""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope(factory: sessionmaker[Session] | None = None) -> Iterator[Session]:
    """Context manager tự động commit khi thành công hoặc rollback khi gặp ngoại lệ."""
    active_factory = factory or get_session_factory()
    session = active_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_health(engine: Engine | None = None) -> tuple[bool, str]:
    """Kiểm tra kết nối CSDL bằng câu truy vấn nhẹ SELECT 1."""
    target_engine = engine or get_engine()
    try:
        with target_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:
        return False, str(exc)
