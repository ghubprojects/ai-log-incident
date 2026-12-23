"""Bộ giả lập sinh nhật ký hệ thống đa dịch vụ (bình thường & sự cố lan truyền dây chuyền).

Chạy độc lập bằng thư viện chuẩn Python (không cần Internet):
    python simulator/generate_logs.py --scenario db_pool_exhaustion --count 20
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))

NORMAL_TEMPLATES: list[tuple[str, str, str]] = [
    ("api-gateway", "INFO", "GET /api/v1/verify status=200 latency_ms={lat} trace_id={trace}"),
    (
        "auth-service",
        "INFO",
        "Token verified for client_unit=UNIT_{unit} latency_ms={lat} trace_id={trace}",
    ),
    (
        "query-service",
        "INFO",
        "Record lookup id={cid} cache_hit=true latency_ms={lat} trace_id={trace}",
    ),
    ("redis-cache", "INFO", "Cache hit ratio=0.96 connected_clients={clients}"),
    ("core-database", "INFO", "Checkpoint complete: wrote {pages} buffers active_conn={conn}/100"),
    ("sync-worker", "INFO", "Batch sync job_id=BATCH_{unit} processed={pages} rows status=SUCCESS"),
]


def _fake_12_digit_id(rng: random.Random) -> str:
    return f"001200{rng.randint(100000, 999999)}"


def generate_log_records(scenario: str, count: int, seed: int = 42) -> list[dict[str, str]]:
    """Sinh danh sách bản ghi nhật ký giả lập theo chuẩn cấu trúc `LogRecord`."""
    rng = random.Random(seed)
    now = datetime.now(VN_TZ)
    records: list[dict[str, str]] = []

    incident_start = max(3, count // 3)

    for idx in range(count):
        ts = (now + timedelta(milliseconds=idx * 250)).isoformat(timespec="milliseconds")
        trace_id = f"tr-{rng.randint(100000, 999999)}"

        if scenario == "db_pool_exhaustion" and idx >= incident_start:
            phase = (idx - incident_start) % 4
            if phase == 0:
                svc, lvl, msg = (
                    "core-database",
                    "ERROR",
                    (
                        "FATAL: remaining connection slots are reserved "
                        f"(active_conn=100/100, wait_lock_ms={rng.randint(4200, 9500)})"
                    ),
                )
            elif phase == 1:
                svc, lvl, msg = (
                    "query-service",
                    "ERROR",
                    (
                        "PoolTimeoutException: failed acquiring DB connection after 5000ms "
                        f"for id={_fake_12_digit_id(rng)} trace_id={trace_id}"
                    ),
                )
            elif phase == 2:
                svc, lvl, msg = (
                    "sync-worker",
                    "ERROR",
                    (
                        "Batch sync aborted: OperationalError connection pool exhausted "
                        f"on core-database trace_id={trace_id}"
                    ),
                )
            else:
                svc, lvl, msg = (
                    "api-gateway",
                    "ERROR",
                    (
                        "HTTP 504 Gateway Timeout upstream=query-service "
                        f"duration_ms=5012 trace_id={trace_id}"
                    ),
                )
        elif scenario == "auth_keystore_error" and idx >= incident_start:
            if idx % 2 == 0:
                svc, lvl, msg = (
                    "auth-service",
                    "ERROR",
                    (
                        "SignatureVerificationError: certificate keystore expired or unreadable "
                        f"api_key=sec_{rng.randint(1000, 9999)} trace_id={trace_id}"
                    ),
                )
            else:
                svc, lvl, msg = (
                    "api-gateway",
                    "WARN",
                    f"HTTP 502 Bad Gateway upstream=auth-service verify_failed trace_id={trace_id}",
                )
        else:
            svc, lvl, tpl = rng.choice(NORMAL_TEMPLATES)
            msg = tpl.format(
                lat=rng.randint(8, 65),
                trace=trace_id,
                unit=rng.randint(10, 63),
                cid=_fake_12_digit_id(rng),
                clients=rng.randint(15, 45),
                pages=rng.randint(40, 250),
                conn=rng.randint(18, 52),
            )

        records.append(
            {
                "timestamp": ts,
                "service": svc,
                "level": lvl,
                "trace_id": trace_id,
                "raw_message": msg,
            }
        )

    return records


def main() -> None:
    parser = argparse.ArgumentParser(description="Bộ giả lập sinh nhật ký sự cố đa dịch vụ")
    parser.add_argument(
        "--scenario",
        choices=["normal", "db_pool_exhaustion", "auth_keystore_error"],
        default="db_pool_exhaustion",
        help="Kịch bản sinh nhật ký",
    )
    parser.add_argument("--count", type=int, default=16, help="Số lượng bản ghi nhật ký cần sinh")
    args = parser.parse_args()

    records = generate_log_records(scenario=args.scenario, count=args.count)
    for record in records:
        print(json.dumps(record, ensure_ascii=False))


if __name__ == "__main__":
    main()
