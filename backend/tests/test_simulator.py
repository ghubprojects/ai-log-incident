"""Kiểm thử đơn vị cho bộ giả lập đa kịch bản, tính năng đẩy API và sự nhất quán SOP."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import yaml

from app.ingestion import LogIngestionPipeline
from app.rca_engine.topology import ServiceDependencyGraph

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_simulator_module():
    script_path = PROJECT_ROOT / "simulator" / "generate_logs.py"
    spec = importlib.util.spec_from_file_location("simulator_generate_logs", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeHttpResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def read(self) -> bytes:
        return self._raw


def test_all_five_scenarios_cluster_cleanly_without_pii_leak() -> None:
    sim = _load_simulator_module()
    records = sim.generate_all_scenarios(count_per_scenario=40, seed=42)
    assert len(records) == 200

    pipeline = LogIngestionPipeline()
    processed = pipeline.process_batch(records)
    assert len(processed) == 200
    assert pipeline.template_miner.template_count == 17

    patterns = [tpl.template_pattern for tpl in pipeline.list_templates()]
    joined_patterns = "\n".join(patterns)

    assert "001200" not in joined_patterns
    assert "sec_" not in joined_patterns
    for rec in processed:
        for val in rec.attributes.values():
            val_str = str(val)
            assert "001200" not in val_str
            assert "sec_" not in val_str

    for signature in (
        "OOM command not allowed",
        "RedisTimeoutError:",
        "CacheFallbackWarning:",
        "SlowUpstreamWarning:",
        "WorkerPoolStarvedError:",
    ):
        assert signature in joined_patterns


def test_push_records_to_api_batches_and_aggregates_stats() -> None:
    sim = _load_simulator_module()
    records = sim.generate_log_records(scenario="redis_oom_eviction", count=12, seed=7)
    captured_batches: list[list[dict[str, str]]] = []

    def _fake_opener(request: Any, timeout: float = 10.0) -> _FakeHttpResponse:
        assert request.get_method() == "POST"
        assert request.get_header("Content-type") == "application/json"
        body = json.loads(request.data.decode("utf-8"))
        batch = body["records"]
        assert 1 <= len(batch) <= 5
        captured_batches.append(batch)
        return _FakeHttpResponse(
            {
                "ingested_count": len(batch),
                "masked_total": 1,
                "unique_templates": 2,
                "window_updated": True,
                "records": [],
            }
        )

    summary = sim.push_records_to_api(
        records,
        "http://localhost:8000/api/v1/logs/ingest",
        batch_size=5,
        opener=_fake_opener,
    )
    assert [len(chunk) for chunk in captured_batches] == [5, 5, 2]
    assert summary["total_sent"] == 12
    assert summary["batches"] == 3
    assert summary["ingested_count"] == 12
    assert summary["masked_total"] == 3
    assert summary["window_updated_batches"] == 3
    assert summary["throughput_eps"] > 0


def test_write_jsonl_roundtrip(tmp_path: Path) -> None:
    sim = _load_simulator_module()
    records = sim.generate_log_records(scenario="query_upstream_timeout", count=10, seed=9)
    out_file = tmp_path / "exports" / "sample.jsonl"

    written = sim.write_jsonl(records, out_file)
    assert written == 10
    lines = out_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 10
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["service"] in {"api-gateway", "auth-service", "query-service", "redis-cache",
                                   "core-database", "sync-worker"}


def test_scenarios_yaml_matches_topology_and_runbooks() -> None:
    topology_path = PROJECT_ROOT / "config" / "service_topology.yaml"
    scenarios_path = PROJECT_ROOT / "simulator" / "scenarios.yaml"
    runbooks_dir = PROJECT_ROOT / "knowledge_base" / "runbooks"

    graph = ServiceDependencyGraph.from_yaml(topology_path)
    registered = set(graph.services)

    with scenarios_path.open("r", encoding="utf-8") as fp:
        scenarios_data = yaml.safe_load(fp)["scenarios"]

    assert len(scenarios_data) == 4
    for name, info in scenarios_data.items():
        root = info["root_cause_service"]
        impacted = info["impacted_services"]
        assert root in registered, f"{name}: root {root} không có trong topology"
        assert set(impacted).issubset(registered), f"{name}: impacted ngoài topology"

        localization = graph.localize([root, *impacted])
        assert localization.root_cause_service == root, (
            f"{name}: RCA kỳ vọng {root}, thực tế {localization.root_cause_service}"
        )

        runbook_id = info["runbook_id"]
        matching_files = list(runbooks_dir.glob(f"{runbook_id}_*.md"))
        assert len(matching_files) == 1, f"Thiếu quy trình SOP cho {runbook_id}"
