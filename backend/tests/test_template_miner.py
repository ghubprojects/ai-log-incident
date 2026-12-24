"""Kiểm thử đơn vị cho bộ trích xuất mẫu Drain3 và đường ống LogIngestionPipeline."""

import importlib.util
from pathlib import Path
from typing import Any

from app.ingestion import LogIngestionPipeline, LogTemplateMiner

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_simulator_generator():
    script_path = PROJECT_ROOT / "simulator" / "generate_logs.py"
    spec = importlib.util.spec_from_file_location("simulator_generate_logs", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate_log_records


def test_pipeline_mines_12_templates_across_simulator_scenarios() -> None:
    generate_log_records = _load_simulator_generator()
    all_records: list[dict[str, Any]] = []
    for scenario in ("normal", "db_pool_exhaustion", "auth_keystore_error"):
        all_records.extend(generate_log_records(scenario=scenario, count=40))

    pipeline = LogIngestionPipeline()
    processed = pipeline.process_batch(all_records)

    assert len(processed) == 120
    assert pipeline.template_miner.template_count == 12

    templates = pipeline.list_templates()
    patterns = [tpl.template_pattern for tpl in templates]
    joined_patterns = "\n".join(patterns)

    # Bảo đảm tuyệt đối không rò rỉ CCCD 12 số hoặc api_key vào mẫu hay thuộc tính
    assert "001200" not in joined_patterns
    assert "sec_" not in joined_patterns
    for rec in processed:
        for val in rec.attributes.values():
            val_str = str(val)
            assert "001200" not in val_str
            assert "sec_" not in val_str

    # Bảo toàn các tín hiệu lỗi kỹ thuật cốt lõi phục vụ phân loại ở Giai đoạn 2
    for signature in (
        "status=200",
        "HTTP 504",
        "HTTP 502",
        "FATAL:",
        "PoolTimeoutException:",
        "SignatureVerificationError:",
    ):
        assert signature in joined_patterns


def test_drain3_state_persistence_roundtrip(tmp_path: Path) -> None:
    state_file = tmp_path / "nested" / "drain3_state.bin"

    miner1 = LogTemplateMiner(state_file=state_file)
    t1 = miner1.mine("GET /api/v1/verify status=200 latency_ms=12 trace_id=tr-100001")
    t2 = miner1.mine("FATAL: remaining connection slots are reserved active_conn=100/100")
    miner1.save_snapshot(reason="unit_test")

    assert state_file.exists()
    assert miner1.template_count == 2

    miner2 = LogTemplateMiner(state_file=state_file)
    assert miner2.template_count == 2

    t1_next = miner2.mine("GET /api/v1/verify status=200 latency_ms=89 trace_id=tr-999999")
    t2_next = miner2.mine("FATAL: remaining connection slots are reserved active_conn=98/100")

    assert t1_next.template_id == t1.template_id
    assert t1_next.template_pattern == t1.template_pattern
    assert t1_next.occurrence_count == 2
    assert t2_next.template_id == t2.template_id
    assert t2_next.occurrence_count == 2


def test_drain3_save_snapshot_respects_min_interval(tmp_path: Path) -> None:
    state_file = tmp_path / "throttled" / "drain3_state.bin"
    miner = LogTemplateMiner(state_file=state_file)
    miner.mine("GET /api/v1/verify status=200 latency_ms=12 trace_id=tr-100001")

    assert miner.save_snapshot(reason="first", min_interval_seconds=60.0) is True
    assert state_file.exists()
    assert miner.save_snapshot(reason="second", min_interval_seconds=60.0) is False
    assert miner.save_snapshot(reason="forced", min_interval_seconds=0.0) is True
