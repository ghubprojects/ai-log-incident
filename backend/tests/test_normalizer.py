"""Kiểm thử đơn vị cho bộ chuẩn hóa nhật ký (LogNormalizer)."""

from datetime import UTC, datetime, timedelta

from app.ingestion.normalizer import VN_TZ, default_normalizer


def test_parse_timestamp_variants_to_vn_timezone() -> None:
    iso_vn = default_normalizer.parse_timestamp("2026-12-23T17:45:00+07:00")
    assert iso_vn == datetime(2026, 12, 23, 17, 45, 0, tzinfo=VN_TZ)

    iso_utc = default_normalizer.parse_timestamp("2026-12-23T10:45:00Z")
    assert iso_utc == datetime(2026, 12, 23, 17, 45, 0, tzinfo=VN_TZ)

    naive_dt = default_normalizer.parse_timestamp(datetime(2026, 12, 23, 17, 45, 0))
    assert naive_dt.tzinfo == VN_TZ

    utc_dt = default_normalizer.parse_timestamp(
        datetime(2026, 12, 23, 10, 45, 0, tzinfo=UTC)
    )
    assert utc_dt.utcoffset() == timedelta(hours=7)
    assert utc_dt.hour == 17

    now_dt = default_normalizer.parse_timestamp(None)
    assert now_dt.tzinfo == VN_TZ


def test_normalize_level_aliases_and_fallback() -> None:
    assert default_normalizer.normalize_level("warning") == "WARN"
    assert default_normalizer.normalize_level("warn") == "WARN"
    assert default_normalizer.normalize_level("err") == "ERROR"
    assert default_normalizer.normalize_level("FATAL") == "CRITICAL"
    assert default_normalizer.normalize_level("debug") == "DEBUG"
    assert default_normalizer.normalize_level("unknown_lvl") == "INFO"
    assert default_normalizer.normalize_level(None) == "INFO"


def test_extract_attributes_types_and_http_status() -> None:
    msg = (
        "HTTP 504 Gateway Timeout upstream=query-service status=504 "
        "latency_ms=5012 ratio=0.96 cache_hit=false code=0012 "
        "citizen_id=<MASKED_ID_12> secret=<MASKED_SECRET>"
    )
    attrs = default_normalizer.extract_attributes(msg)
    assert attrs["upstream"] == "query-service"
    assert attrs["status"] == 504
    assert attrs["latency_ms"] == 5012
    assert attrs["ratio"] == 0.96
    assert attrs["cache_hit"] is False
    # Chuỗi có số 0 đứng đầu và token đã che mờ phải giữ nguyên kiểu str
    assert attrs["code"] == "0012"
    assert attrs["citizen_id"] == "<MASKED_ID_12>"
    assert attrs["secret"] == "<MASKED_SECRET>"
    assert attrs["http_status"] == 504


def test_normalize_trace_id_precedence() -> None:
    with_explicit = default_normalizer.normalize(
        service=" api-gateway ",
        level="warning",
        sanitized_message="GET /api/v1/verify status=200 trace_id=tr-111111",
        trace_id="tr-999999",
    )
    assert with_explicit.service == "api-gateway"
    assert with_explicit.level == "WARN"
    assert with_explicit.trace_id == "tr-999999"

    from_message = default_normalizer.normalize(
        service="query-service",
        level="ERROR",
        sanitized_message="Lookup failed trace_id=tr-222222",
    )
    assert from_message.trace_id == "tr-222222"

    without_trace = default_normalizer.normalize(
        service="redis-cache",
        level="INFO",
        sanitized_message="Cache hit ratio=0.96 connected_clients=20",
    )
    assert without_trace.trace_id is None
