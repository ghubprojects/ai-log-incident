"""Kiểm thử tích hợp cho API thu thập theo lô, tra cứu tập trung và cửa sổ Redis."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.cache import SlidingWindowStore
from app.db import LogRepository, create_db_engine, get_db_session
from app.ingestion import LogIngestionPipeline, LogTemplateMiner
from app.main import app
from app.services.log_service import LogIngestionService, get_log_service

PROJECT_ROOT = Path(__file__).resolve().parents[2]
client = TestClient(app)


class _InMemoryPipeline:
    def __init__(self, store: _InMemoryRedis) -> None:
        self._store = store
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def hincrby(self, key: str, field: str, amount: int = 1) -> _InMemoryPipeline:
        self._ops.append(("hincrby", (key, field, amount)))
        return self

    def sadd(self, key: str, member: str) -> _InMemoryPipeline:
        self._ops.append(("sadd", (key, member)))
        return self

    def expire(self, key: str, ttl: int) -> _InMemoryPipeline:
        self._ops.append(("expire", (key, ttl)))
        return self

    def hgetall(self, key: str) -> _InMemoryPipeline:
        self._ops.append(("hgetall", (key,)))
        return self

    def smembers(self, key: str) -> _InMemoryPipeline:
        self._ops.append(("smembers", (key,)))
        return self

    def execute(self) -> list[Any]:
        results = [getattr(self._store, name)(*args) for name, args in self._ops]
        self._ops.clear()
        return results


class _InMemoryRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self) -> _InMemoryPipeline:
        return _InMemoryPipeline(self)

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        bucket = self.hashes.setdefault(key, {})
        val = int(bucket.get(field, "0")) + amount
        bucket[field] = str(val)
        return val

    def sadd(self, key: str, member: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.add(member)
        return len(bucket) - before

    def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def ping(self) -> bool:
        return True


class _FailingRedisPipeline:
    def __getattr__(self, name: str):
        def _noop(*args: Any, **kwargs: Any) -> _FailingRedisPipeline:
            return self

        if name == "execute":
            def _raise() -> None:
                raise RedisConnectionError("Redis offline")

            return _raise
        return _noop


class _FailingRedis:
    def pipeline(self) -> _FailingRedisPipeline:
        return _FailingRedisPipeline()

    def ping(self) -> bool:
        raise RedisConnectionError("Redis offline")


class _FailingSession:
    def scalars(self, *args: Any, **kwargs: Any) -> Any:
        raise OperationalError("SELECT 1", {}, Exception("DB down"))

    def rollback(self) -> None:
        return None


def _setup_sqlite_factory(tmp_path: Path) -> tuple[Any, sessionmaker[Session]]:
    db_path = tmp_path / "test_api_logs.db"
    cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")

    engine = create_db_engine(f"sqlite:///{db_path}")
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    return engine, factory


def test_ingest_batch_query_templates_and_window_metrics(tmp_path: Path) -> None:
    engine, factory = _setup_sqlite_factory(tmp_path)
    pipeline = LogIngestionPipeline(
        template_miner=LogTemplateMiner(state_file=tmp_path / "drain3_state.bin")
    )
    log_service = LogIngestionService(
        pipeline=pipeline,
        log_repository=LogRepository(),
        window_store=SlidingWindowStore(redis_client=_InMemoryRedis()),
    )

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    try:
        now_iso = datetime.now(UTC).isoformat(timespec="seconds")
        ingest_payload = {
            "records": [
                {
                    "timestamp": now_iso,
                    "service": "api-gateway",
                    "level": "INFO",
                    "raw_message": "GET /api/v1/verify status=200 latency_ms=15 trace_id=tr-900001",
                },
                {
                    "timestamp": now_iso,
                    "service": "query-service",
                    "level": "INFO",
                    "raw_message": (
                        "Record lookup id=001200889911 cache_hit=true "
                        "latency_ms=22 trace_id=tr-900001"
                    ),
                },
                {
                    "timestamp": now_iso,
                    "service": "core-database",
                    "level": "ERROR",
                    "raw_message": (
                        "FATAL: remaining connection slots are reserved "
                        "(active_conn=100/100, wait_lock_ms=6500)"
                    ),
                },
                {
                    "timestamp": now_iso,
                    "service": "query-service",
                    "level": "ERROR",
                    "raw_message": (
                        "PoolTimeoutException: failed acquiring DB connection after 5000ms "
                        "for id=001200889922 trace_id=tr-900002"
                    ),
                },
                {
                    "timestamp": now_iso,
                    "service": "sync-worker",
                    "level": "ERROR",
                    "raw_message": (
                        "Batch sync aborted: OperationalError connection pool exhausted "
                        "api_key=sec_9988 trace_id=tr-900002"
                    ),
                },
                {
                    "timestamp": now_iso,
                    "service": "api-gateway",
                    "level": "ERROR",
                    "raw_message": (
                        "HTTP 504 Gateway Timeout upstream=query-service "
                        "duration_ms=5012 trace_id=tr-900002"
                    ),
                },
            ]
        }

        ingest_res = client.post("/api/v1/logs/ingest", json=ingest_payload)
        assert ingest_res.status_code == 201
        ingest_body = ingest_res.json()
        assert ingest_body["ingested_count"] == 6
        assert ingest_body["masked_total"] == 3
        assert ingest_body["unique_templates"] == 6
        assert ingest_body["window_updated"] is True

        joined_msgs = "\n".join(rec["sanitized_message"] for rec in ingest_body["records"])
        assert "001200889911" not in joined_msgs
        assert "001200889922" not in joined_msgs
        assert "sec_9988" not in joined_msgs
        assert "<MASKED_ID_12>" in joined_msgs
        assert "<MASKED_SECRET>" in joined_msgs

        db_logs_res = client.get(
            "/api/v1/logs",
            params={"service": "core-database", "level": "ERROR"},
        )
        assert db_logs_res.status_code == 200
        db_logs = db_logs_res.json()
        assert db_logs["total_returned"] == 1
        assert db_logs["items"][0]["service"] == "core-database"
        assert db_logs["items"][0]["level"] == "ERROR"

        trace_res = client.get("/api/v1/logs", params={"trace_id": "tr-900001"})
        assert trace_res.status_code == 200
        assert trace_res.json()["total_returned"] == 2

        tpl_res = client.get("/api/v1/templates")
        assert tpl_res.status_code == 200
        templates = tpl_res.json()
        assert len(templates) == 6
        assert sum(item["occurrence_count"] for item in templates) == 6

        win_res = client.get(
            "/api/v1/metrics/window",
            params={"service": "core-database", "window_minutes": 5},
        )
        assert win_res.status_code == 200
        win_body = win_res.json()
        assert win_body["total_count"] == 1
        assert win_body["error_rate"] == 1.0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ingest_batch_succeeds_when_redis_is_unavailable(tmp_path: Path) -> None:
    engine, factory = _setup_sqlite_factory(tmp_path)
    pipeline = LogIngestionPipeline(
        template_miner=LogTemplateMiner(state_file=tmp_path / "drain3_state.bin")
    )
    log_service = LogIngestionService(
        pipeline=pipeline,
        log_repository=LogRepository(),
        window_store=SlidingWindowStore(redis_client=_FailingRedis()),
    )

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    try:
        res = client.post(
            "/api/v1/logs/ingest",
            json={
                "records": [
                    {
                        "service": "core-database",
                        "level": "ERROR",
                        "raw_message": "FATAL: remaining connection slots are reserved",
                    }
                ]
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["ingested_count"] == 1
        assert body["window_updated"] is False

        logs_res = client.get("/api/v1/logs", params={"service": "core-database"})
        assert logs_res.status_code == 200
        assert logs_res.json()["total_returned"] == 1

        win_res = client.get("/api/v1/metrics/window", params={"service": "core-database"})
        assert win_res.status_code == 503
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_logs_endpoints_return_503_when_database_fails(tmp_path: Path) -> None:
    pipeline = LogIngestionPipeline(
        template_miner=LogTemplateMiner(state_file=tmp_path / "drain3_state.bin")
    )
    log_service = LogIngestionService(
        pipeline=pipeline,
        log_repository=LogRepository(),
        window_store=SlidingWindowStore(redis_client=_InMemoryRedis()),
    )

    app.dependency_overrides[get_db_session] = lambda: _FailingSession()
    app.dependency_overrides[get_log_service] = lambda: log_service
    try:
        ingest_res = client.post(
            "/api/v1/logs/ingest",
            json={
                "records": [
                    {
                        "service": "query-service",
                        "level": "ERROR",
                        "raw_message": "PoolTimeoutException: failed acquiring DB connection",
                    }
                ]
            },
        )
        assert ingest_res.status_code == 503

        logs_res = client.get("/api/v1/logs")
        assert logs_res.status_code == 503

        tpl_res = client.get("/api/v1/templates")
        assert tpl_res.status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_ingest_batch_rejects_empty_records() -> None:
    res = client.post("/api/v1/logs/ingest", json={"records": []})
    assert res.status_code == 422
