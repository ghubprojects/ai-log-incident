"""Kiểm thử đơn vị cho bộ đếm cửa sổ trượt (SlidingWindowStore) trên Redis."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.cache import SlidingWindowStore
from app.ingestion import LogIngestionPipeline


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
        results: list[Any] = []
        for op_name, args in self._ops:
            results.append(getattr(self._store, op_name)(*args))
        self._ops.clear()
        return results


class _InMemoryRedis:
    """Giả lập tối giản Redis client phục vụ kiểm thử đơn vị không cần mạng."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self) -> _InMemoryPipeline:
        return _InMemoryPipeline(self)

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        bucket = self.hashes.setdefault(key, {})
        new_val = int(bucket.get(field, "0")) + amount
        bucket[field] = str(new_val)
        return new_val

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


def test_sliding_window_metrics_and_ttl() -> None:
    fake_redis = _InMemoryRedis()
    store = SlidingWindowStore(redis_client=fake_redis, bucket_ttl_seconds=3600)

    now = datetime(2026, 12, 23, 10, 30, 0, tzinfo=UTC)

    # Sự kiện cũ hơn 10 phút: phải bị loại khỏi cửa sổ 5 phút
    store.record(
        service="query-service",
        level="ERROR",
        template_id="T0008",
        timestamp=now - timedelta(minutes=10),
    )
    store.record(
        service="sync-worker",
        level="INFO",
        template_id="T0006",
        timestamp=now - timedelta(minutes=8),
    )

    # Sự kiện nằm trong cửa sổ 5 phút gần nhất
    store.record(
        service="query-service",
        level="INFO",
        template_id="T0005",
        timestamp=now - timedelta(minutes=2),
    )
    store.record(
        service="query-service",
        level="ERROR",
        template_id="T0008",
        timestamp=now - timedelta(minutes=1),
    )
    store.record(
        service="query-service",
        level="CRITICAL",
        template_id="T0008",
        timestamp=now,
    )

    metrics = store.get_service_metrics("query-service", window_minutes=5, now=now)
    assert metrics.service == "query-service"
    assert metrics.window_minutes == 5
    assert metrics.total_count == 3
    assert metrics.level_counts == {"INFO": 1, "ERROR": 1, "CRITICAL": 1}
    assert metrics.template_counts == {"T0005": 1, "T0008": 2}
    assert metrics.error_rate == round(2 / 3, 4)

    active = store.get_active_services(window_minutes=5, now=now)
    assert active == ["query-service"]

    # Toàn bộ khóa được tạo phải có TTL đúng bằng bucket_ttl_seconds
    all_keys = set(fake_redis.hashes.keys()) | set(fake_redis.sets.keys())
    assert len(all_keys) > 0
    assert all(fake_redis.ttls.get(key) == 3600 for key in all_keys)


def test_sliding_window_record_batch_and_ping() -> None:
    fake_redis = _InMemoryRedis()
    store = SlidingWindowStore(redis_client=fake_redis, bucket_ttl_seconds=7200)
    pipeline = LogIngestionPipeline()

    anchor = datetime(2026, 12, 23, 11, 0, 0, tzinfo=UTC)
    processed = pipeline.process_batch(
        [
            {
                "timestamp": (anchor - timedelta(minutes=1)).isoformat(),
                "service": "core-database",
                "level": "ERROR",
                "raw_message": "FATAL: remaining connection slots are reserved active_conn=100/100",
            },
            {
                "timestamp": anchor.isoformat(),
                "service": "api-gateway",
                "level": "INFO",
                "raw_message": "GET /api/v1/verify status=200 latency_ms=14 trace_id=tr-100001",
            },
        ]
    )

    recorded = store.record_batch(processed)
    assert recorded == 2
    assert store.ping() == (True, "ok")
    assert store.get_active_services(window_minutes=5, now=anchor) == [
        "api-gateway",
        "core-database",
    ]
    db_metrics = store.get_service_metrics("core-database", window_minutes=5, now=anchor)
    gw_metrics = store.get_service_metrics("api-gateway", window_minutes=5, now=anchor)
    assert db_metrics.error_rate == 1.0
    assert gw_metrics.error_rate == 0.0
