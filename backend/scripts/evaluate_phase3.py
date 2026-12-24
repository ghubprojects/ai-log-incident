"""Đánh giá định lượng toàn chuỗi Giai đoạn 3 (Ingestion, ML, RCA, RAG + LLM Advisor).

Cách chạy từ thư mục gốc dự án:
    python backend/scripts/evaluate_phase3.py
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import tracemalloc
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
from app.llm_advisor import (  # noqa: E402
    AdvisorConfig,
    IncidentContext,
    KnowledgeRetriever,
    LocalAdvisorEngine,
)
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


def _load_simulator_module() -> Any:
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


def _load_or_fit_models(
    sim: Any,
    pipeline: LogIngestionPipeline,
    extractor: WindowFeatureExtractor,
) -> tuple[HybridAnomalyDetector, ErrorClassifier, float, float]:
    if settings.anomaly_model_file.is_file() and settings.error_classifier_model_file.is_file():
        detector = HybridAnomalyDetector.load(settings.anomaly_model_file)
        classifier = ErrorClassifier.load(settings.error_classifier_model_file)
        anom_kb = round(settings.anomaly_model_file.stat().st_size / 1024.0, 2)
        cls_kb = round(settings.error_classifier_model_file.stat().st_size / 1024.0, 2)
        return detector, classifier, anom_kb, cls_kb

    normal_windows: list[Any] = []
    for seed in range(1, 21):
        processed = pipeline.process_batch(
            sim.generate_log_records(scenario="normal", count=24, seed=seed)
        )
        normal_windows.extend(extractor.extract(processed, window_seconds=60))
    detector = HybridAnomalyDetector().fit(normal_windows)

    train_texts: list[str] = []
    train_labels: list[ErrorCategory] = []
    for seed in range(1, 16):
        for scenario, (_, category, _) in SCENARIO_SPECS.items():
            processed = pipeline.process_batch(
                sim.generate_log_records(scenario=scenario, count=36, seed=seed)
            )
            train_texts.append(_extract_error_summary(processed))
            train_labels.append(category)
    classifier = ErrorClassifier().fit(train_texts, train_labels)
    return detector, classifier, 0.0, 0.0


def evaluate_phase3(
    *,
    eval_seeds: int = 6,
    use_gguf: bool = False,
) -> dict[str, Any]:
    """Chạy benchmark toàn chuỗi từ Log Ingestion, ML, RCA tới RAG & AI Advisor."""
    already_tracing = tracemalloc.is_tracing()
    if not already_tracing:
        tracemalloc.start()
    else:
        tracemalloc.reset_peak()

    try:
        sim = _load_simulator_module()
        pipeline = LogIngestionPipeline()
        extractor = WindowFeatureExtractor()
        correlator = TemporalEventCorrelator(correlation_window_seconds=120)
        graph = ServiceDependencyGraph.from_yaml(settings.service_topology_file)
        catalog = RunbookCatalog(settings.runbooks_dir)
        localizer = MultiSignalRootCauseLocalizer(graph=graph, runbook_catalog=catalog)

        detector, classifier, anom_kb, cls_kb = _load_or_fit_models(sim, pipeline, extractor)

        retriever = KnowledgeRetriever(settings.knowledge_base_dir)
        advisor_engine = LocalAdvisorEngine(
            retriever=retriever,
            config=AdvisorConfig(
                enabled=bool(use_gguf),
                model_file=settings.llm_model_file if use_gguf else None,
                n_ctx=settings.llm_n_ctx,
                n_threads=settings.llm_n_threads,
                max_tokens=settings.llm_max_tokens,
                temperature=settings.llm_temperature,
                timeout_seconds=settings.llm_timeout_seconds,
                top_k_chunks=settings.llm_top_k_chunks,
            ),
        )

        # 1. Benchmark Ingestion Throughput & kiểm tra lọc PII/Secret
        bench_records = sim.generate_all_scenarios(count_per_scenario=40, seed=42)
        bench_pipeline = LogIngestionPipeline()
        t_pipe = time.perf_counter()
        bench_processed = bench_pipeline.process_batch(bench_records)
        pipe_elapsed_sec = max(time.perf_counter() - t_pipe, 1e-6)
        throughput_eps = round(len(bench_records) / pipe_elapsed_sec, 2)

        sensitive_probe_tokens = (
            "001200889911",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig456",
            "dXNlcjpwYXNz",
            "SuperSecret99",
        )
        probe_record = bench_pipeline.process(
            service="query-service",
            level="ERROR",
            raw_message=(
                f"id={sensitive_probe_tokens[0]} Authorization: Basic {sensitive_probe_tokens[2]} "
                f"Bearer {sensitive_probe_tokens[1]} "
                f"postgresql://ailog_admin:{sensitive_probe_tokens[3]}@db:5432/app"
            ),
        )
        pii_leak_count = sum(
            1 for token in sensitive_probe_tokens if token in probe_record.sanitized_message
        )
        pii_leak_count += sum(
            1
            for rec in bench_processed
            if "001200" in rec.sanitized_message or "sec_" in rec.sanitized_message
        )

        # 2. Đánh giá ML + RCA + RAG + AI Advisor trên 6 kịch bản (normal + 5 lỗi)
        y_anom_true: list[int] = []
        y_anom_pred: list[int] = []
        anom_latencies_ms: list[float] = []
        normal_windows = 0
        normal_fp = 0

        for seed in range(500, 500 + eval_seeds):
            processed = pipeline.process_batch(
                sim.generate_log_records(scenario="normal", count=24, seed=seed)
            )
            windows = extractor.extract(processed, window_seconds=60)
            for win in windows:
                t0 = time.perf_counter()
                ev = detector.score_window(win)
                anom_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                y_anom_true.append(0)
                y_anom_pred.append(1 if ev.is_anomaly else 0)
                normal_windows += 1
                if ev.is_anomaly:
                    normal_fp += 1

        y_cls_true: list[str] = []
        y_cls_pred: list[str] = []
        cls_latencies_ms: list[float] = []

        rca_total = 0
        rca_top1_hits = 0
        runbook_hits = 0

        rag_top1_total = 0
        rag_top1_hits = 0
        citation_total = 0
        citation_hits = 0
        advisor_latencies_ms: list[float] = []

        for seed in range(700, 700 + eval_seeds):
            for idx, (scenario, (expected_root, expected_cat, expected_sop)) in enumerate(
                SCENARIO_SPECS.items()
            ):
                processed = pipeline.process_batch(
                    sim.generate_log_records(scenario=scenario, count=40, seed=seed)
                )
                windows = extractor.extract(processed, window_seconds=60)
                events: list[Any] = []
                for win in windows:
                    t0 = time.perf_counter()
                    ev = detector.score_window(win)
                    anom_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                    events.append(ev)
                    if win.service == expected_root:
                        y_anom_true.append(1)
                        y_anom_pred.append(1 if ev.is_anomaly else 0)

                t_cls = time.perf_counter()
                cls_res = classifier.classify_logs(processed)
                cls_latencies_ms.append((time.perf_counter() - t_cls) * 1000.0)
                y_cls_true.append(expected_cat.value)
                y_cls_pred.append(cls_res.error_category.value)

                clusters = correlator.correlate(events, only_anomalies=True)
                rca_total += 1
                analysis = localizer.analyze(clusters[0], cls_res) if clusters else None
                if analysis is not None:
                    if analysis.root_cause_service == expected_root:
                        rca_top1_hits += 1
                    if analysis.runbook_id == expected_sop:
                        runbook_hits += 1

                error_msgs = [
                    rec.sanitized_message
                    for rec in processed
                    if rec.level in {"ERROR", "CRITICAL", "WARN"}
                ]
                symptom_query = " ".join(dict.fromkeys(error_msgs[:6]))
                rag_hits = retriever.retrieve(symptom_query, top_k=1)
                rag_top1_total += 1
                if rag_hits and rag_hits[0].chunk.doc_id == expected_sop:
                    rag_top1_hits += 1

                context = IncidentContext(
                    incident_id=f"INC-BENCH-{seed}-{idx + 1:02d}",
                    title=analysis.title if analysis else f"Sự cố {scenario}",
                    severity=analysis.severity if analysis else "HIGH",
                    error_category=(
                        analysis.error_category if analysis else cls_res.error_category.value
                    ),
                    root_cause_service=(
                        analysis.root_cause_service if analysis else expected_root
                    ),
                    impacted_services=analysis.impacted_services if analysis else (),
                    blast_radius=analysis.blast_radius if analysis else (),
                    suspected_cause=analysis.suspected_cause if analysis else None,
                    runbook_id=analysis.runbook_id if analysis else None,
                    anomaly_score=clusters[0].max_anomaly_score if clusters else 0.9,
                    representative_logs=tuple(dict.fromkeys(error_msgs))[:6],
                )
                advice = advisor_engine.advise(context)
                advisor_latencies_ms.append(advice.latency_ms)
                citation_total += 1
                if any(cit.doc_id == expected_sop for cit in advice.citations):
                    citation_hits += 1

        # Kiểm chứng rò rỉ PII đầu ra của LocalAdvisorEngine
        pii_advice = advisor_engine.advise(
            IncidentContext(
                incident_id="INC-PII-PROBE",
                title=f"Lỗi id={sensitive_probe_tokens[0]}",
                severity="HIGH",
                error_category="DB_POOL_EXHAUSTION",
                root_cause_service="core-database",
                suspected_cause=(
                    f"postgresql://ailog_admin:{sensitive_probe_tokens[3]}@db:5432/app "
                    f"Authorization: Basic {sensitive_probe_tokens[2]}"
                ),
                runbook_id="SOP-001",
                representative_logs=(
                    f"Bearer {sensitive_probe_tokens[1]} id={sensitive_probe_tokens[0]}",
                ),
            )
        )
        advisor_combined = "\n".join(
            [
                pii_advice.summary,
                pii_advice.root_cause_explanation,
                *pii_advice.recommended_steps,
                pii_advice.raw_response,
            ]
        )
        advisor_pii_leak_count = sum(
            1 for token in sensitive_probe_tokens if token in advisor_combined
        )

        anom_prec, anom_rec, anom_f1, _ = precision_recall_fscore_support(
            y_anom_true,
            y_anom_pred,
            average="binary",
            zero_division=0,
        )
        cls_acc = float(accuracy_score(y_cls_true, y_cls_pred))
        cls_macro_f1 = float(f1_score(y_cls_true, y_cls_pred, average="macro", zero_division=0))

        _current_bytes, peak_bytes = tracemalloc.get_traced_memory()
        status_info = advisor_engine.get_status()

        return {
            "ingestion_metrics": {
                "benchmark_records": len(bench_records),
                "unique_templates": bench_pipeline.template_miner.template_count,
                "pipeline_throughput_eps": throughput_eps,
                "pii_leak_count": pii_leak_count,
            },
            "anomaly_metrics": {
                "evaluated_windows": len(y_anom_true),
                "normal_windows": normal_windows,
                "false_positive_rate": round(normal_fp / max(1, normal_windows), 4),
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
            },
            "advisor_metrics": {
                "advisor_mode": status_info.active_mode,
                "knowledge_documents": status_info.knowledge_documents,
                "knowledge_chunks": status_info.knowledge_chunks,
                "rag_top1_sop_hit_rate": round(rag_top1_hits / max(1, rag_top1_total), 4),
                "rag_citation_hit_rate": round(citation_hits / max(1, citation_total), 4),
                "advisor_pii_leak_count": advisor_pii_leak_count,
                "advisor_p95_latency_ms": round(
                    float(np.percentile(advisor_latencies_ms, 95)), 3
                ),
            },
            "resources": {
                "peak_traced_memory_mb": round(peak_bytes / (1024.0 * 1024.0), 2),
                "anomaly_model_kb": anom_kb,
                "classifier_model_kb": cls_kb,
            },
        }
    finally:
        if not already_tracing:
            tracemalloc.stop()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Thực nghiệm đánh giá toàn chuỗi hệ thống Giai đoạn 3 (100% Offline)."
    )
    parser.add_argument("--eval-seeds", type=int, default=6, help="Số seed đánh giá mỗi kịch bản.")
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Đường dẫn tùy chọn để lưu báo cáo JSON.",
    )
    parser.add_argument(
        "--use-gguf",
        action="store_true",
        help="Kích hoạt suy luận Local GGUF thật nếu có mô hình .gguf và llama-cpp-python.",
    )
    args = parser.parse_args()

    report = evaluate_phase3(
        eval_seeds=max(1, args.eval_seeds),
        use_gguf=args.use_gguf,
    )
    formatted = json.dumps(report, ensure_ascii=False, indent=2)
    print(formatted)

    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(formatted, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
