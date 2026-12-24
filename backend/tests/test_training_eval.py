"""Kiểm thử đánh giá định lượng quy trình huấn luyện mô hình ML nội bộ."""

from __future__ import annotations

import importlib.util
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_train_module():
    script_path = PROJECT_ROOT / "backend" / "scripts" / "train_ml_models.py"
    spec = importlib.util.spec_from_file_location("train_ml_models", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_train_and_evaluate_meets_phase2_acceptance_criteria(tmp_path: Path) -> None:
    trainer = _load_train_module()
    model_dir = tmp_path / "models"

    report = trainer.train_and_evaluate(
        output_dir=model_dir,
        save_models=True,
        train_normal_seeds=15,
        eval_normal_seeds=8,
        train_error_seeds=12,
        eval_error_seeds=5,
    )

    anomaly_file = model_dir / "anomaly_iforest.joblib"
    classifier_file = model_dir / "error_classifier_lgbm.joblib"
    assert anomaly_file.exists()
    assert classifier_file.exists()
    assert report["artifacts"]["anomaly_model_kb"] < 5120.0
    assert report["artifacts"]["classifier_model_kb"] < 5120.0

    assert report["anomaly_metrics"]["f1_score"] >= 0.90
    assert report["anomaly_metrics"]["false_positive_rate"] <= 0.05

    assert report["classification_metrics"]["accuracy"] >= 0.95
    assert report["classification_metrics"]["macro_f1"] >= 0.95

    assert report["rca_metrics"]["top1_accuracy"] == 1.0
    assert report["rca_metrics"]["runbook_top1_hit_rate"] == 1.0
    assert report["rca_metrics"]["missing_intermediate_service_passed"] is True

    assert report["performance"]["pipeline_throughput_eps"] > 0
