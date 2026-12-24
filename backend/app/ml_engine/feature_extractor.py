"""Phân hệ 2: Trích xuất vector đặc trưng theo cửa sổ thời gian cho từng dịch vụ."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from app.ingestion.normalizer import VN_TZ

FEATURE_NAMES: tuple[str, ...] = (
    "total_count",
    "error_count",
    "warn_count",
    "error_rate",
    "unique_templates",
    "template_entropy",
    "p95_latency_ms",
)

_LATENCY_KEYS: tuple[str, ...] = ("latency_ms", "duration_ms", "wait_lock_ms")


def _to_vn_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        text = value.strip()
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=VN_TZ)
    return dt.astimezone(VN_TZ)


def _floor_window(ts: datetime, window_seconds: int) -> datetime:
    epoch_sec = int(ts.timestamp())
    bucket_epoch = (epoch_sec // window_seconds) * window_seconds
    return datetime.fromtimestamp(bucket_epoch, tz=VN_TZ)


def _read_field(record: Any, name: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


@dataclass(frozen=True)
class ServiceWindowFeatures:
    """Vector đặc trưng tổng hợp của một dịch vụ trong một cửa sổ thời gian."""

    service: str
    window_start: datetime
    window_end: datetime
    total_count: int
    error_count: int
    warn_count: int
    error_rate: float
    warn_rate: float
    unique_templates: int
    template_entropy: float
    p95_latency_ms: float
    template_ids: tuple[str, ...]
    trace_ids: tuple[str, ...]
    first_error_at: datetime | None

    def to_vector(self) -> list[float]:
        """Trả về vector 7 đặc trưng số theo đúng thứ tự FEATURE_NAMES."""
        return [
            float(self.total_count),
            float(self.error_count),
            float(self.warn_count),
            float(self.error_rate),
            float(self.unique_templates),
            float(self.template_entropy),
            float(self.p95_latency_ms),
        ]

    def to_dict(self) -> dict[str, Any]:
        """Chuyển đổi sang từ điển tuần tự hóa JSON để lưu cột features."""
        return {
            "total_count": self.total_count,
            "error_count": self.error_count,
            "warn_count": self.warn_count,
            "error_rate": self.error_rate,
            "warn_rate": self.warn_rate,
            "unique_templates": self.unique_templates,
            "template_entropy": self.template_entropy,
            "p95_latency_ms": self.p95_latency_ms,
            "template_ids": list(self.template_ids),
            "trace_ids": list(self.trace_ids),
            "first_error_at": (
                self.first_error_at.isoformat(timespec="milliseconds")
                if self.first_error_at is not None
                else None
            ),
        }


_BucketEntry = tuple[datetime, str, str, str | None, dict[str, Any]]


class WindowFeatureExtractor:
    """Gom nhóm bản ghi nhật ký đã chuẩn hóa thành đặc trưng cửa sổ cho lõi ML."""

    def extract(
        self,
        records: Iterable[Any],
        *,
        window_seconds: int = 60,
    ) -> list[ServiceWindowFeatures]:
        """Trích xuất danh sách ServiceWindowFeatures sắp xếp theo thời gian và dịch vụ."""
        safe_window = max(1, window_seconds)
        buckets: dict[tuple[str, datetime], list[_BucketEntry]] = defaultdict(list)

        for rec in records:
            raw_ts = _read_field(rec, "timestamp")
            if raw_ts is None:
                continue
            ts = _to_vn_datetime(raw_ts)
            raw_service = str(_read_field(rec, "service", "unknown-service")).strip()
            service = raw_service or "unknown-service"
            level = str(_read_field(rec, "level", "INFO")).strip().upper()
            template_id = str(_read_field(rec, "template_id", "T0000")).strip() or "T0000"
            raw_trace = _read_field(rec, "trace_id")
            trace_id = str(raw_trace).strip() if raw_trace else None
            attrs_raw = _read_field(rec, "attributes")
            attrs = dict(attrs_raw) if isinstance(attrs_raw, Mapping) else {}

            win_start = _floor_window(ts, safe_window)
            buckets[(service, win_start)].append((ts, level, template_id, trace_id, attrs))

        features_list: list[ServiceWindowFeatures] = []
        delta = timedelta(seconds=safe_window)

        for (service, win_start), items in buckets.items():
            total_count = len(items)
            error_count = 0
            warn_count = 0
            template_counter: Counter[str] = Counter()
            trace_set: set[str] = set()
            latencies: list[float] = []
            first_error_at: datetime | None = None

            for ts, level, template_id, trace_id, attrs in items:
                if level in {"ERROR", "CRITICAL"}:
                    error_count += 1
                    if first_error_at is None or ts < first_error_at:
                        first_error_at = ts
                elif level == "WARN":
                    warn_count += 1
                    if first_error_at is None or ts < first_error_at:
                        first_error_at = ts

                template_counter[template_id] += 1
                if trace_id:
                    trace_set.add(trace_id)

                for key in _LATENCY_KEYS:
                    if key in attrs:
                        val = attrs[key]
                        if isinstance(val, (int, float)) and not isinstance(val, bool):
                            latencies.append(float(val))

            error_rate = round(error_count / total_count, 4) if total_count > 0 else 0.0
            warn_rate = round(warn_count / total_count, 4) if total_count > 0 else 0.0

            entropy = 0.0
            if total_count > 0:
                for cnt in template_counter.values():
                    prob = cnt / total_count
                    if prob > 0.0:
                        entropy -= prob * math.log2(prob)

            p95_latency = round(float(np.percentile(latencies, 95)), 2) if latencies else 0.0

            features_list.append(
                ServiceWindowFeatures(
                    service=service,
                    window_start=win_start,
                    window_end=win_start + delta,
                    total_count=total_count,
                    error_count=error_count,
                    warn_count=warn_count,
                    error_rate=error_rate,
                    warn_rate=warn_rate,
                    unique_templates=len(template_counter),
                    template_entropy=round(entropy, 4),
                    p95_latency_ms=p95_latency,
                    template_ids=tuple(sorted(template_counter.keys())),
                    trace_ids=tuple(sorted(trace_set)),
                    first_error_at=first_error_at,
                )
            )

        features_list.sort(key=lambda item: (item.window_start, item.service))
        return features_list
