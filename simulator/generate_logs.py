"""Bộ giả lập sinh nhật ký hệ thống đa dịch vụ (bình thường & sự cố lan truyền dây chuyền).

Chạy độc lập bằng thư viện chuẩn Python (không cần Internet):
    python simulator/generate_logs.py --scenario db_pool_exhaustion --count 20
    python simulator/generate_logs.py --scenario all --count 40 `
        --push-api http://localhost:8000/api/v1/logs/ingest
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

VN_TZ = timezone(timedelta(hours=7))

SCENARIOS: tuple[str, ...] = (
    "normal",
    "db_pool_exhaustion",
    "auth_keystore_error",
    "redis_oom_eviction",
    "query_upstream_timeout",
    "network_partition_error",
)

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
        elif scenario == "redis_oom_eviction" and idx >= incident_start:
            phase = (idx - incident_start) % 4
            if phase == 0:
                svc, lvl, msg = (
                    "redis-cache",
                    "ERROR",
                    (
                        "OOM command not allowed when used memory > maxmemory "
                        f"(used_mb=128/128, evicted_keys={rng.randint(250, 1200)})"
                    ),
                )
            elif phase == 1:
                svc, lvl, msg = (
                    "auth-service",
                    "ERROR",
                    (
                        "RedisTimeoutError: session cache read failed after 1500ms "
                        f"client_unit=UNIT_{rng.randint(10, 63)} trace_id={trace_id}"
                    ),
                )
            elif phase == 2:
                svc, lvl, msg = (
                    "query-service",
                    "WARN",
                    (
                        "CacheFallbackWarning: redis-cache unavailable, falling back to "
                        f"core-database id={_fake_12_digit_id(rng)} "
                        f"latency_ms={rng.randint(350, 890)} trace_id={trace_id}"
                    ),
                )
            else:
                svc, lvl, msg = (
                    "api-gateway",
                    "WARN",
                    (
                        "SlowUpstreamWarning: elevated response latency upstream=query-service "
                        f"duration_ms={rng.randint(2100, 3900)} trace_id={trace_id}"
                    ),
                )
        elif scenario == "query_upstream_timeout" and idx >= incident_start:
            phase = (idx - incident_start) % 2
            if phase == 0:
                svc, lvl, msg = (
                    "query-service",
                    "ERROR",
                    (
                        "WorkerPoolStarvedError: query execution exceeded deadline 4500ms "
                        f"cpu_pct={rng.randint(92, 99)} id={_fake_12_digit_id(rng)} "
                        f"trace_id={trace_id}"
                    ),
                )
            else:
                svc, lvl, msg = (
                    "api-gateway",
                    "ERROR",
                    (
                        "HTTP 504 Gateway Timeout upstream=query-service "
                        f"duration_ms={rng.randint(5001, 5250)} trace_id={trace_id}"
                    ),
                )
        elif scenario == "network_partition_error" and idx >= incident_start:
            phase = (idx - incident_start) % 2
            if phase == 0:
                svc, lvl, msg = (
                    "sync-worker",
                    "ERROR",
                    (
                        "ConnectionRefusedError: connection refused while dialing "
                        f"core-database:5432 socket timeout trace_id={trace_id}"
                    ),
                )
            else:
                svc, lvl, msg = (
                    "sync-worker",
                    "ERROR",
                    (
                        "BrokenPipeError: connection reset by peer dns lookup failed "
                        f"network unreachable batch_id=BATCH_{rng.randint(10, 63)} "
                        f"trace_id={trace_id}"
                    ),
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


def generate_all_scenarios(count_per_scenario: int, seed: int = 42) -> list[dict[str, str]]:
    """Sinh dữ liệu tổng hợp qua toàn bộ 6 kịch bản bình thường và sự cố lan truyền."""
    combined: list[dict[str, str]] = []
    for offset, scenario in enumerate(SCENARIOS):
        combined.extend(
            generate_log_records(
                scenario=scenario,
                count=count_per_scenario,
                seed=seed + offset,
            )
        )
    return combined


def write_jsonl(records: Sequence[dict[str, str]], output_path: Path) -> int:
    """Ghi danh sách bản ghi nhật ký ra tệp JSON Lines cục bộ."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fp:
        for record in records:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    return len(records)


def push_records_to_api(
    records: Sequence[dict[str, str]],
    api_url: str,
    *,
    batch_size: int = 50,
    delay_ms: int = 0,
    timeout: float = 10.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Đẩy các bản ghi nhật ký theo lô vào REST API thu thập tập trung bằng urllib chuẩn."""
    safe_batch = max(1, min(batch_size, 1000))
    active_opener = opener or urllib.request.urlopen
    started = time.perf_counter()

    batches = 0
    ingested_count = 0
    masked_total = 0
    window_updated_batches = 0

    for start in range(0, len(records), safe_batch):
        chunk = list(records[start : start + safe_batch])
        body_bytes = json.dumps({"records": chunk}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            api_url,
            data=body_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with active_opener(req, timeout=timeout) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))

        batches += 1
        ingested_count += int(resp_data.get("ingested_count", len(chunk)))
        masked_total += int(resp_data.get("masked_total", 0))
        if resp_data.get("window_updated"):
            window_updated_batches += 1

        if delay_ms > 0 and start + safe_batch < len(records):
            time.sleep(delay_ms / 1000.0)

    elapsed_sec = max(time.perf_counter() - started, 1e-6)
    elapsed_ms = round(elapsed_sec * 1000, 2)
    throughput_eps = round(len(records) / elapsed_sec, 2) if records else 0.0

    return {
        "total_sent": len(records),
        "batches": batches,
        "ingested_count": ingested_count,
        "masked_total": masked_total,
        "window_updated_batches": window_updated_batches,
        "elapsed_ms": elapsed_ms,
        "throughput_eps": throughput_eps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Bộ giả lập sinh nhật ký sự cố đa dịch vụ")
    parser.add_argument(
        "--scenario",
        choices=[*SCENARIOS, "all"],
        default="db_pool_exhaustion",
        help="Kịch bản sinh nhật ký (hoặc 'all' để chạy cả 5 kịch bản)",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=16,
        help="Số lượng bản ghi mỗi kịch bản",
    )
    parser.add_argument("--seed", type=int, default=42, help="Hạt giống ngẫu nhiên tái lập")
    parser.add_argument(
        "--push-api",
        default=None,
        help="URL endpoint thu thập theo lô (vd: http://localhost:8000/api/v1/logs/ingest)",
    )
    parser.add_argument("--batch-size", type=int, default=50, help="Kích thước mỗi lô gửi API")
    parser.add_argument(
        "--delay-ms",
        type=int,
        default=0,
        help="Độ trễ giữa các lô tính bằng mili-giây",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Đường dẫn tệp JSONL đầu ra (tùy chọn)",
    )
    args = parser.parse_args()

    if args.scenario == "all":
        records = generate_all_scenarios(count_per_scenario=args.count, seed=args.seed)
    else:
        records = generate_log_records(
            scenario=args.scenario,
            count=args.count,
            seed=args.seed,
        )

    if args.output is not None:
        written = write_jsonl(records, args.output)
        if not args.push_api:
            print(json.dumps({"written_records": written, "output": str(args.output)}))
            return

    if args.push_api:
        try:
            summary = push_records_to_api(
                records,
                args.push_api,
                batch_size=args.batch_size,
                delay_ms=args.delay_ms,
            )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            print(
                f"Lỗi HTTP {exc.code} khi gửi nhật ký tới {args.push_api}: {detail}",
                file=sys.stderr,
            )
            sys.exit(1)
        except urllib.error.URLError as exc:
            print(
                f"Không thể kết nối tới API {args.push_api}: {exc.reason}",
                file=sys.stderr,
            )
            sys.exit(1)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return

    for record in records:
        print(json.dumps(record, ensure_ascii=False))


if __name__ == "__main__":
    main()
