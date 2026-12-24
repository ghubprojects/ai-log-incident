"""Kiểm thử đánh giá định lượng toàn chuỗi Giai đoạn 3 (Ingestion, ML, RCA, RAG + Advisor)."""

from __future__ import annotations

import importlib.util
from typing import Any

from tests.conftest import PROJECT_ROOT


def _load_eval_module() -> Any:
    script_path = PROJECT_ROOT / "backend" / "scripts" / "evaluate_phase3.py"
    spec = importlib.util.spec_from_file_location("evaluate_phase3", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_phase3_end_to_end_benchmark_meets_acceptance_criteria() -> None:
    evaluator = _load_eval_module()
    report = evaluator.evaluate_phase3(eval_seeds=3, use_gguf=False)

    assert report["ingestion_metrics"]["pii_leak_count"] == 0
    assert report["ingestion_metrics"]["pipeline_throughput_eps"] > 0

    assert report["anomaly_metrics"]["f1_score"] >= 0.90
    assert report["anomaly_metrics"]["false_positive_rate"] <= 0.05

    assert report["classification_metrics"]["accuracy"] >= 0.95
    assert report["classification_metrics"]["macro_f1"] >= 0.95

    assert report["rca_metrics"]["top1_accuracy"] == 1.0
    assert report["rca_metrics"]["runbook_top1_hit_rate"] == 1.0

    assert report["advisor_metrics"]["rag_top1_sop_hit_rate"] >= 0.95
    assert report["advisor_metrics"]["rag_citation_hit_rate"] >= 0.95
    assert report["advisor_metrics"]["advisor_pii_leak_count"] == 0

    assert report["resources"]["peak_traced_memory_mb"] < 512.0
