"""Bộ đếm cửa sổ trượt thời gian thực trên Redis theo từng phút (Sliding Window Store)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import redis

from app.core.config import settings
from app.ingestion.pipeline import ProcessedLogRecord


@dataclass(frozen=True)
class WindowMetrics:
    """Thống kê tần suất log và tỷ lệ lỗi của một dịch vụ trong cửa sổ trượt."""

    service: str
    window_minutes: int
    total_count: int
    level_counts: dict[str, int]
    template_counts: dict[str, int]
    error_rate: float


def _to_utc_bucket(timestamp: datetime | None) -> str:
    if timestamp is None:
        ts_utc = datetime.now(UTC)
    elif timestamp.tzinfo is None:
        ts_utc = timestamp.replace(tzinfo=UTC)
    else:
        ts_utc = timestamp.astimezone(UTC)
    return ts_utc.strftime("%Y%m%d%H%M")


class SlidingWindowStore:
    """Quản lý bộ đếm thống kê theo xô 1 phút trên Redis phục vụ phát hiện bất thường."""

    def __init__(
        self,
        redis_client: Any | None = None,
        *,
        bucket_ttl_seconds: int | None = None,
        key_prefix: str = "ailog:win",
    ) -> None:
        self._ttl = (
            bucket_ttl_seconds
            if bucket_ttl_seconds is not None
            else settings.redis_window_ttl_seconds
        )
        self._key_prefix = key_prefix
        if redis_client is not None:
            self._client = redis_client
        else:
            self._client = redis.Redis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )

    def _service_bucket_key(self, service: str, bucket: str) -> str:
        return f"{self._key_prefix}:svc:{service}:{bucket}"

    def _services_set_key(self, bucket: str) -> str:
        return f"{self._key_prefix}:services:{bucket}"

    def _enqueue_record(
        self,
        pipe: Any,
        *,
        service: str,
        level: str,
        template_id: str,
        timestamp: datetime | None,
    ) -> None:
        norm_service = service.strip() or "unknown-service"
        norm_level = level.strip().upper() or "INFO"
        bucket = _to_utc_bucket(timestamp)
        svc_key = self._service_bucket_key(norm_service, bucket)
        services_key = self._services_set_key(bucket)

        pipe.hincrby(svc_key, "total", 1)
        pipe.hincrby(svc_key, f"lvl:{norm_level}", 1)
        pipe.hincrby(svc_key, f"tpl:{template_id}", 1)
        pipe.expire(svc_key, self._ttl)
        pipe.sadd(services_key, norm_service)
        pipe.expire(services_key, self._ttl)

    def record(
        self,
        *,
        service: str,
        level: str,
        template_id: str,
        timestamp: datetime | None = None,
    ) -> None:
        """Ghi nhận một sự kiện nhật ký vào bộ đếm cửa sổ trượt."""
        pipe = self._client.pipeline()
        self._enqueue_record(
            pipe,
            service=service,
            level=level,
            template_id=template_id,
            timestamp=timestamp,
        )
        pipe.execute()

    def record_batch(self, records: Sequence[ProcessedLogRecord]) -> int:
        """Ghi nhận hàng loạt bản ghi đã xử lý chỉ trong một Redis pipeline."""
        if not records:
            return 0
        pipe = self._client.pipeline()
        for rec in records:
            self._enqueue_record(
                pipe,
                service=rec.service,
                level=rec.level,
                template_id=rec.template_id,
                timestamp=rec.timestamp,
            )
        pipe.execute()
        return len(records)

    def _recent_buckets(self, window_minutes: int, now: datetime | None) -> list[str]:
        safe_window = max(1, window_minutes)
        anchor = now if now is not None else datetime.now(UTC)
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=UTC)
        else:
            anchor = anchor.astimezone(UTC)
        return [_to_utc_bucket(anchor - timedelta(minutes=offset)) for offset in range(safe_window)]

    def get_service_metrics(
        self,
        service: str,
        *,
        window_minutes: int = 5,
        now: datetime | None = None,
    ) -> WindowMetrics:
        """Tổng hợp số lượng log theo mức độ, mẫu và tỷ lệ lỗi trong `window_minutes` phút."""
        norm_service = service.strip() or "unknown-service"
        safe_window = max(1, window_minutes)
        buckets = self._recent_buckets(safe_window, now)

        pipe = self._client.pipeline()
        for bucket in buckets:
            pipe.hgetall(self._service_bucket_key(norm_service, bucket))
        bucket_hashes = pipe.execute()

        total_count = 0
        level_counts: dict[str, int] = {}
        template_counts: dict[str, int] = {}

        for raw_hash in bucket_hashes:
            if not raw_hash:
                continue
            for field, val_raw in raw_hash.items():
                count = int(val_raw)
                if field == "total":
                    total_count += count
                elif field.startswith("lvl:"):
                    lvl = field[4:]
                    level_counts[lvl] = level_counts.get(lvl, 0) + count
                elif field.startswith("tpl:"):
                    tpl = field[4:]
                    template_counts[tpl] = template_counts.get(tpl, 0) + count

        error_total = level_counts.get("ERROR", 0) + level_counts.get("CRITICAL", 0)
        error_rate = round(error_total / total_count, 4) if total_count > 0 else 0.0

        return WindowMetrics(
            service=norm_service,
            window_minutes=safe_window,
            total_count=total_count,
            level_counts=level_counts,
            template_counts=template_counts,
            error_rate=error_rate,
        )

    def get_active_services(
        self,
        *,
        window_minutes: int = 5,
        now: datetime | None = None,
    ) -> list[str]:
        """Liệt kê các dịch vụ có phát sinh nhật ký trong `window_minutes` phút gần nhất."""
        buckets = self._recent_buckets(window_minutes, now)
        pipe = self._client.pipeline()
        for bucket in buckets:
            pipe.smembers(self._services_set_key(bucket))
        bucket_sets = pipe.execute()

        active: set[str] = set()
        for members in bucket_sets:
            if members:
                active.update(members)
        return sorted(active)

    def ping(self) -> tuple[bool, str]:
        """Kiểm tra trạng thái kết nối tới máy chủ Redis."""
        try:
            ok = bool(self._client.ping())
            return (True, "ok") if ok else (False, "ping returned false")
        except Exception as exc:
            return False, str(exc)


@lru_cache(maxsize=1)
def get_window_store() -> SlidingWindowStore:
    """Cung cấp singleton SlidingWindowStore dùng chung connection pool Redis."""
    return SlidingWindowStore()
