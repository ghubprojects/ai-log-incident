"""Công cụ huấn luyện và đánh giá định lượng mô hình ML nội bộ (100% Offline, thuần CPU).

Cách chạy từ thư mục gốc dự án:
    python backend/scripts/train_ml_models.py
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import accuracy_score, f1_score, precision_recall_fscore_support

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.ingestion import LogIngestionPipeline  # noqa: E402
from app.ml_engine import (  # noqa: E402
    ErrorCategory,
    ErrorClassifier,
    HybridAnomalyDetector,
    TemporalEventCorrelator,
    WindowFeatureExtractor,
)
from app.rca_engine import (  # noqa: E402
    MultiSignalRootCauseLocalizer,
    RunbookCatalog,
    ServiceDependencyGraph,
)

SCENARIO_SPECS: dict[str, tuple[str, ErrorCategory, str]] = {
    "db_pool_exhaustion": ("core-database", ErrorCategory.DB_POOL_EXHAUSTION, "SOP-001"),
    "auth_keystore_error": ("auth-service", ErrorCategory.AUTH_FAILURE, "SOP-002"),
    "redis_oom_eviction": ("redis-cache", ErrorCategory.RESOURCE_SATURATION, "SOP-003"),
    "query_upstream_timeout": ("query-service", ErrorCategory.UPSTREAM_TIMEOUT, "SOP-004"),
    "network_partition_error": ("sync-worker", ErrorCategory.NETWORK_ERROR, "SOP-005"),
}

_NETWORK_ERROR_SAMPLES: tuple[str, ...] = (
    "query-service ConnectionRefusedError: connection refused while dialing core-database",
    "sync-worker ConnectionResetError: connection reset by peer socket timeout",
    "auth-service BrokenPipeError: broken pipe writing to redis-cache",
    "api-gateway NetworkError: dns lookup failed for upstream query-service",
    "query-service OSError: network unreachable no route to host core-database",
)


def _load_simulator_module():
    script_path = PROJECT_ROOT / "simulator" / "generate_logs.py"
    spec = importlib.util.spec_from_file_location("simulator_generate_logs", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Không thể nạp bộ giả lập tại {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _extract_error_summary(processed_records: list[Any]) -> str:
    chunks = [
        f"{rec.service} {rec.template_pattern}"
        for rec in processed_records
        if rec.level in {"ERROR", "CRITICAL", "WARN"}
    ]
    return " ".join(dict.fromkeys(chunks))


def train_and_evaluate(
    *,
    output_dir: Path | None = None,
    save_models: bool = True,
    train_normal_seeds: int = 30,
    eval_normal_seeds: int = 12,
    train_error_seeds: int = 20,
    eval_error_seeds: int = 8,
) -> dict[str, Any]:
    """Huấn luyện IsolationForest + LightGBM trên dữ liệu nội bộ và đánh giá trên tập tách biệt."""
    sim = _load_simulator_module()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()

    # 1. Huấn luyện HybridAnomalyDetector (chỉ dùng dữ liệu bình thường đa mức tải)
    train_normal_windows: list[Any] = []
    load_counts = (24, 48, 96, 180)
    for seed in range(1, train_normal_seeds + 1):
        count = load_counts[seed % len(load_counts)]
        processed = pipeline.process_batch(
            sim.generate_log_records(scenario="normal", count=count, seed=seed)
        )
        train_normal_windows.extend(extractor.extract(processed, window_seconds=60))

    detector = HybridAnomalyDetector().fit(train_normal_windows)

    # 2. Huấn luyện ErrorClassifier (LightGBM + TF-IDF) với tỷ lệ 5 lớp cân bằng 1:1:1:1:1
    train_texts: list[str] = []
    train_labels: list[ErrorCategory] = []
    for seed in range(1, train_error_seeds + 1):
        for scenario, (_, category, _) in SCENARIO_SPECS.items():
            if scenario == "network_partition_error" and seed % 2 == 0:
                net_sample = _NETWORK_ERROR_SAMPLES[(seed // 2) % len(_NETWORK_ERROR_SAMPLES)]
                train_texts.append(f"{net_sample} port={5400 + seed}")
                train_labels.append(category)
            else:
                processed = pipeline.process_batch(
                    sim.generate_log_records(scenario=scenario, count=32, seed=seed)
                )
                train_texts.append(_extract_error_summary(processed))
                train_labels.append(category)

    classifier = ErrorClassifier().fit(train_texts, train_labels)

    # 3. Lưu và nạp lại mô hình cục bộ 100% Offline
    target_dir = output_dir or settings.models_dir
    anomaly_path = target_dir / settings.anomaly_model_file.name
    classifier_path = target_dir / settings.error_classifier_model_file.name

    if save_models:
        detector.save(anomaly_path)
        classifier.save(classifier_path)
        eval_detector = HybridAnomalyDetector.load(anomaly_path)
        eval_classifier = ErrorClassifier.load(classifier_path)
        anomaly_kb = round(anomaly_path.stat().st_size / 1024.0, 2)
        classifier_kb = round(classifier_path.stat().st_size / 1024.0, 2)
    else:
        eval_detector = detector
        eval_classifier = classifier
        anomaly_kb = 0.0
        classifier_kb = 0.0

    # 4. Đánh giá Anomaly Detection trên các seed chưa từng thấy
    y_anom_true: list[int] = []
    y_anom_pred: list[int] = []
    anom_latencies_ms: list[float] = []
    normal_window_count = 0
    normal_false_positives = 0

    for seed in range(500, 500 + eval_normal_seeds):
        processed = pipeline.process_batch(
            sim.generate_log_records(scenario="normal", count=24, seed=seed)
        )
        windows = extractor.extract(processed, window_seconds=60)
        for win in windows:
            t0 = time.perf_counter()
            ev = eval_detector.score_window(win)
            anom_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            y_anom_true.append(0)
            y_anom_pred.append(1 if ev.is_anomaly else 0)
            normal_window_count += 1
            if ev.is_anomaly:
                normal_false_positives += 1

    # 5. Đánh giá Error Classification, Multi-Signal RCA và Runbook Matching
    graph = ServiceDependencyGraph.from_yaml(settings.service_topology_file)
    catalog = RunbookCatalog(settings.runbooks_dir)
    localizer = MultiSignalRootCauseLocalizer(graph=graph, runbook_catalog=catalog)
    correlator = TemporalEventCorrelator(correlation_window_seconds=120)

    y_cls_true: list[str] = []
    y_cls_pred: list[str] = []
    cls_latencies_ms: list[float] = []

    rca_total = 0
    rca_top1_hits = 0
    runbook_hits = 0

    for idx, seed in enumerate(range(700, 700 + eval_error_seeds)):
        for scenario, (expected_root, expected_cat, expected_sop) in SCENARIO_SPECS.items():
            processed = pipeline.process_batch(
                sim.generate_log_records(scenario=scenario, count=40, seed=seed)
            )
            windows = extractor.extract(processed, window_seconds=60)
            events: list[Any] = []
            for win in windows:
                t0 = time.perf_counter()
                ev = eval_detector.score_window(win)
                anom_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                events.append(ev)
                if win.service == expected_root:
                    y_anom_true.append(1)
                    y_anom_pred.append(1 if ev.is_anomaly else 0)

            t_cls = time.perf_counter()
            cls_res = eval_classifier.classify_logs(processed)
            cls_latencies_ms.append((time.perf_counter() - t_cls) * 1000.0)
            y_cls_true.append(expected_cat.value)
            y_cls_pred.append(cls_res.error_category.value)

            clusters = correlator.correlate(events, only_anomalies=True)
            rca_total += 1
            if clusters:
                analysis = localizer.analyze(clusters[0], cls_res)
                if analysis.root_cause_service == expected_root:
                    rca_top1_hits += 1
                if analysis.runbook_id == expected_sop:
                    runbook_hits += 1

        # Bổ sung mẫu đánh giá NETWORK_ERROR
        net_msg = _NETWORK_ERROR_SAMPLES[(idx + 2) % len(_NETWORK_ERROR_SAMPLES)]
        t_cls = time.perf_counter()
        net_pred = eval_classifier.classify_text(f"{net_msg} port={6100 + idx}")
        cls_latencies_ms.append((time.perf_counter() - t_cls) * 1000.0)
        y_cls_true.append(ErrorCategory.NETWORK_ERROR.value)
        y_cls_pred.append(net_pred.error_category.value)

    # Kiểm chứng thêm kịch bản thiếu log dịch vụ trung gian (query-service im lặng)
    degraded_raw = [
        rec
        for rec in sim.generate_log_records(scenario="db_pool_exhaustion", count=40, seed=950)
        if rec["service"] != "query-service"
    ]
    degraded_processed = pipeline.process_batch(degraded_raw)
    degraded_events = eval_detector.detect(extractor.extract(degraded_processed, window_seconds=60))
    degraded_clusters = correlator.correlate(degraded_events, only_anomalies=True)
    degraded_cls = eval_classifier.classify_logs(degraded_processed)
    degraded_rca_ok = False
    if degraded_clusters:
        degraded_analysis = localizer.analyze(degraded_clusters[0], degraded_cls)
        degraded_rca_ok = degraded_analysis.root_cause_service == "core-database"
        rca_total += 1
        if degraded_rca_ok:
            rca_top1_hits += 1
        if degraded_analysis.runbook_id == "SOP-001":
            runbook_hits += 1

    # 6. Đo thông lượng xử lý pipeline (EPS) trên 200 bản ghi tổng hợp
    bench_records = sim.generate_all_scenarios(count_per_scenario=40, seed=42)
    bench_pipeline = LogIngestionPipeline()
    t_pipe = time.perf_counter()
    bench_pipeline.process_batch(bench_records)
    pipe_elapsed_sec = max(time.perf_counter() - t_pipe, 1e-6)
    throughput_eps = round(len(bench_records) / pipe_elapsed_sec, 2)

    anom_prec, anom_rec, anom_f1, _ = precision_recall_fscore_support(
        y_anom_true,
        y_anom_pred,
        average="binary",
        zero_division=0,
    )
    cls_acc = float(accuracy_score(y_cls_true, y_cls_pred))
    cls_macro_f1 = float(f1_score(y_cls_true, y_cls_pred, average="macro", zero_division=0))

    return {
        "training_samples": {
            "normal_windows": len(train_normal_windows),
            "classifier_documents": len(train_texts),
        },
        "anomaly_metrics": {
            "evaluated_windows": len(y_anom_true),
            "normal_windows": normal_window_count,
            "false_positive_rate": round(normal_false_positives / max(1, normal_window_count), 4),
            "precision": round(float(anom_prec), 4),
            "recall": round(float(anom_rec), 4),
            "f1_score": round(float(anom_f1), 4),
            "p95_latency_ms": round(float(np.percentile(anom_latencies_ms, 95)), 3),
        },
        "classification_metrics": {
            "evaluated_cases": len(y_cls_true),
            "accuracy": round(cls_acc, 4),
            "macro_f1": round(cls_macro_f1, 4),
            "p95_latency_ms": round(float(np.percentile(cls_latencies_ms, 95)), 3),
        },
        "rca_metrics": {
            "evaluated_incidents": rca_total,
            "top1_accuracy": round(rca_top1_hits / max(1, rca_total), 4),
            "runbook_top1_hit_rate": round(runbook_hits / max(1, rca_total), 4),
            "missing_intermediate_service_passed": degraded_rca_ok,
        },
        "performance": {
            "pipeline_benchmark_records": len(bench_records),
            "pipeline_throughput_eps": throughput_eps,
        },
        "artifacts": {
            "saved": save_models,
            "anomaly_model_file": str(anomaly_path) if save_models else None,
            "anomaly_model_kb": anomaly_kb,
            "classifier_model_file": str(classifier_path) if save_models else None,
            "classifier_model_kb": classifier_kb,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Huấn luyện và đánh giá mô hình ML nội bộ (Offline)"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Thư mục lưu mô hình cục bộ (mặc định: models/)",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Chỉ chạy đánh giá trên RAM, không ghi tệp trọng số",
    )
    parser.add_argument(
        "--report-output",
        type=Path,
        default=None,
        help="Đường dẫn tệp JSON lưu kết quả đánh giá (tùy chọn)",
    )
    args = parser.parse_args()

    report = train_and_evaluate(
        output_dir=args.output_dir,
        save_models=not args.no_save,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report_output is not None:
        args.report_output.parent.mkdir(parents=True, exist_ok=True)
        args.report_output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
