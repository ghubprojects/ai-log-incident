"""Kiểm thử đơn vị cho bộ phân loại nhóm lỗi (LightGBM + Tập luật) và tương quan sự kiện."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

from app.ingestion import LogIngestionPipeline
from app.ingestion.normalizer import VN_TZ
from app.ml_engine import (
    AnomalyEvent,
    ErrorCategory,
    ErrorClassifier,
    HybridAnomalyDetector,
    ServiceWindowFeatures,
    TemporalEventCorrelator,
    WindowFeatureExtractor,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SCENARIO_CATEGORIES: dict[str, ErrorCategory] = {
    "db_pool_exhaustion": ErrorCategory.DB_POOL_EXHAUSTION,
    "auth_keystore_error": ErrorCategory.AUTH_FAILURE,
    "redis_oom_eviction": ErrorCategory.RESOURCE_SATURATION,
    "query_upstream_timeout": ErrorCategory.UPSTREAM_TIMEOUT,
}


def _load_simulator_generator():
    script_path = PROJECT_ROOT / "simulator" / "generate_logs.py"
    spec = importlib.util.spec_from_file_location("simulator_generate_logs", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate_log_records


def _build_error_summary_text(records) -> str:
    chunks = [
        f"{rec.service} {rec.template_pattern}"
        for rec in records
        if rec.level in {"ERROR", "CRITICAL", "WARN"}
    ]
    return " ".join(dict.fromkeys(chunks))


def _make_anomaly_event(
    *,
    service: str,
    window_start: datetime,
    first_error_at: datetime,
    score: float,
    trace_ids: tuple[str, ...] = (),
    template_ids: tuple[str, ...] = ("T0001",),
) -> AnomalyEvent:
    features = ServiceWindowFeatures(
        service=service,
        window_start=window_start,
        window_end=window_start + timedelta(seconds=60),
        total_count=10,
        error_count=5,
        warn_count=0,
        error_rate=0.5,
        warn_rate=0.0,
        unique_templates=len(template_ids),
        template_entropy=0.5,
        p95_latency_ms=1200.0,
        template_ids=template_ids,
        trace_ids=trace_ids,
        first_error_at=first_error_at,
    )
    return AnomalyEvent(
        service=service,
        window_start=window_start,
        window_end=window_start + timedelta(seconds=60),
        anomaly_score=score,
        is_anomaly=True,
        detector_mode="hybrid",
        reasons=("error_rate_spike",),
        features=features,
    )


def test_rule_based_classifier_identifies_all_four_scenarios_and_network_error() -> None:
    generate_log_records = _load_simulator_generator()
    pipeline = LogIngestionPipeline()
    classifier = ErrorClassifier()
    assert not classifier.is_fitted

    for scenario, expected_cat in SCENARIO_CATEGORIES.items():
        processed = pipeline.process_batch(
            generate_log_records(scenario=scenario, count=40, seed=42)
        )
        result = classifier.classify_logs(processed)
        assert result.classifier_mode == "rule_based"
        assert result.error_category == expected_cat, f"{scenario}: {result}"
        assert result.confidence >= 0.55

    net_result = classifier.classify_text(
        "ConnectionRefusedError: connection refused while dialing core-database:5432",
        service="query-service",
    )
    assert net_result.error_category == ErrorCategory.NETWORK_ERROR
    assert net_result.confidence >= 0.55


def test_lightgbm_classifier_fit_save_load_and_predict(tmp_path: Path) -> None:
    generate_log_records = _load_simulator_generator()
    pipeline = LogIngestionPipeline()

    texts: list[str] = []
    labels: list[ErrorCategory] = []

    for seed in range(1, 16):
        for scenario, cat in SCENARIO_CATEGORIES.items():
            processed = pipeline.process_batch(
                generate_log_records(scenario=scenario, count=30, seed=seed)
            )
            texts.append(_build_error_summary_text(processed))
            labels.append(cat)

        texts.append(
            f"query-service ConnectionRefusedError: connection refused to host port {5400 + seed} "
            "broken pipe socket timeout"
        )
        labels.append(ErrorCategory.NETWORK_ERROR)

    classifier = ErrorClassifier().fit(texts, labels)
    assert classifier.is_fitted

    model_path = tmp_path / "models" / "error_classifier_lgbm.joblib"
    classifier.save(model_path)
    assert model_path.exists()

    loaded = ErrorClassifier.load(model_path)
    assert loaded.is_fitted

    for scenario, expected_cat in SCENARIO_CATEGORIES.items():
        unseen = pipeline.process_batch(
            generate_log_records(scenario=scenario, count=30, seed=999)
        )
        res = loaded.classify_logs(unseen)
        assert res.classifier_mode == "lightgbm"
        assert res.error_category == expected_cat
        assert res.confidence >= 0.70

    net_unseen = loaded.classify_text(
        "ConnectionRefusedError: connection refused network unreachable",
        service="sync-worker",
    )
    assert net_unseen.classifier_mode == "lightgbm"
    assert net_unseen.error_category == ErrorCategory.NETWORK_ERROR
    assert net_unseen.confidence >= 0.70


def test_temporal_correlator_groups_cascading_incident_and_splits_distant_incidents() -> None:
    t0 = datetime(2026, 12, 24, 9, 0, 0, tzinfo=VN_TZ)
    t_distant = t0 + timedelta(minutes=15)

    events = [
        _make_anomaly_event(
            service="api-gateway",
            window_start=t0,
            first_error_at=t0 + timedelta(seconds=5),
            score=0.82,
            trace_ids=("tr-777001",),
            template_ids=("T0010",),
        ),
        _make_anomaly_event(
            service="core-database",
            window_start=t0,
            first_error_at=t0 + timedelta(seconds=1),
            score=0.95,
            trace_ids=(),
            template_ids=("T0007",),
        ),
        _make_anomaly_event(
            service="query-service",
            window_start=t0,
            first_error_at=t0 + timedelta(seconds=3),
            score=0.89,
            trace_ids=("tr-777001",),
            template_ids=("T0008",),
        ),
        _make_anomaly_event(
            service="api-gateway",
            window_start=t_distant,
            first_error_at=t_distant + timedelta(seconds=4),
            score=0.76,
            trace_ids=("tr-888002",),
            template_ids=("T0011",),
        ),
        _make_anomaly_event(
            service="auth-service",
            window_start=t_distant,
            first_error_at=t_distant + timedelta(seconds=2),
            score=0.91,
            trace_ids=("tr-888002",),
            template_ids=("T0012",),
        ),
    ]

    correlator = TemporalEventCorrelator(correlation_window_seconds=120)
    clusters = correlator.correlate(events)
    assert len(clusters) == 2

    first_cluster, second_cluster = clusters
    assert first_cluster.anomalous_services == ("api-gateway", "core-database", "query-service")
    assert first_cluster.shared_trace_ids == ("tr-777001",)
    assert (
        first_cluster.service_first_seen["core-database"]
        < first_cluster.service_first_seen["query-service"]
        < first_cluster.service_first_seen["api-gateway"]
    )
    assert first_cluster.max_anomaly_score == 0.95

    assert second_cluster.anomalous_services == ("api-gateway", "auth-service")
    assert second_cluster.shared_trace_ids == ("tr-888002",)
    assert (
        second_cluster.service_first_seen["auth-service"]
        < second_cluster.service_first_seen["api-gateway"]
    )


def test_end_to_end_ml_pipeline_on_redis_oom_scenario() -> None:
    generate_log_records = _load_simulator_generator()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()
    detector = HybridAnomalyDetector()
    correlator = TemporalEventCorrelator(correlation_window_seconds=120)
    classifier = ErrorClassifier()

    processed = pipeline.process_batch(
        generate_log_records(scenario="redis_oom_eviction", count=40, seed=42)
    )
    windows = extractor.extract(processed, window_seconds=60)
    events = detector.detect(windows)
    clusters = correlator.correlate(events)

    assert len(clusters) == 1
    assert "redis-cache" in clusters[0].anomalous_services

    classification = classifier.classify_logs(processed)
    assert classification.error_category == ErrorCategory.RESOURCE_SATURATION
