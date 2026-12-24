"""Kiểm thử đơn vị cho bộ đếm cửa sổ trượt (SlidingWindowStore) trên Redis."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.cache import SlidingWindowStore
from app.ingestion import LogIngestionPipeline
from tests.conftest import InMemoryRedis


def test_sliding_window_metrics_and_ttl() -> None:
    fake_redis = InMemoryRedis()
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
    fake_redis = InMemoryRedis()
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
