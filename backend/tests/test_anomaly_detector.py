"""Kiểm thử đơn vị cho trích xuất đặc trưng cửa sổ và phát hiện bất thường lai."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker

from app.db import AnomalyRepository, create_db_engine, session_scope
from app.ingestion import LogIngestionPipeline
from app.ingestion.normalizer import VN_TZ
from app.ml_engine import HybridAnomalyDetector, ServiceWindowFeatures, WindowFeatureExtractor
from tests.conftest import PROJECT_ROOT, load_simulator_generator

SCENARIO_ROOT_CAUSES: dict[str, str] = {
    "db_pool_exhaustion": "core-database",
    "auth_keystore_error": "auth-service",
    "redis_oom_eviction": "redis-cache",
    "query_upstream_timeout": "query-service",
}


def test_feature_extractor_computes_rates_entropy_and_p95_latency() -> None:
    extractor = WindowFeatureExtractor()
    base_ts = datetime(2026, 12, 24, 8, 30, 10, tzinfo=VN_TZ)
    records = [
        {
            "timestamp": base_ts,
            "service": "query-service",
            "level": "INFO",
            "template_id": "T0005",
            "trace_id": "tr-100001",
            "attributes": {"latency_ms": 20},
        },
        {
            "timestamp": base_ts + timedelta(seconds=5),
            "service": "query-service",
            "level": "ERROR",
            "template_id": "T0008",
            "trace_id": "tr-100002",
            "attributes": {"latency_ms": 5000},
        },
        {
            "timestamp": base_ts + timedelta(seconds=10),
            "service": "query-service",
            "level": "WARN",
            "template_id": "T0008",
            "trace_id": "tr-100002",
            "attributes": {"latency_ms": 600},
        },
        {
            "timestamp": base_ts + timedelta(seconds=15),
            "service": "query-service",
            "level": "INFO",
            "template_id": "T0005",
            "trace_id": None,
            "attributes": {"latency_ms": 40},
        },
    ]

    windows = extractor.extract(records, window_seconds=60)
    assert len(windows) == 1
    win = windows[0]
    assert win.service == "query-service"
    assert win.total_count == 4
    assert win.error_count == 1
    assert win.warn_count == 1
    assert win.error_rate == 0.25
    assert win.warn_rate == 0.25
    assert win.unique_templates == 2
    assert math.isclose(win.template_entropy, 1.0, rel_tol=1e-4)
    assert win.p95_latency_ms > 4000.0
    assert win.template_ids == ("T0005", "T0008")
    assert win.trace_ids == ("tr-100001", "tr-100002")
    assert win.first_error_at == base_ts + timedelta(seconds=5)
    assert len(win.to_vector()) == 7
    assert win.to_dict()["error_count"] == 1


def test_cold_start_statistical_mode_detects_all_four_scenarios_without_false_positives() -> None:
    generate_log_records = load_simulator_generator()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()
    detector = HybridAnomalyDetector()
    assert not detector.is_fitted

    normal_processed = pipeline.process_batch(generate_log_records(scenario="normal", count=60))
    normal_windows = extractor.extract(normal_processed, window_seconds=60)
    normal_events = detector.detect(normal_windows)
    assert len(normal_events) > 0
    assert all(ev.detector_mode == "statistical" for ev in normal_events)
    assert sum(1 for ev in normal_events if ev.is_anomaly) == 0

    for scenario, expected_root in SCENARIO_ROOT_CAUSES.items():
        processed = pipeline.process_batch(generate_log_records(scenario=scenario, count=40))
        windows = extractor.extract(processed, window_seconds=60)
        events = detector.detect(windows)
        anomalous_services = {ev.service for ev in events if ev.is_anomaly}
        assert expected_root in anomalous_services, (
            f"{scenario}: không phát hiện dịch vụ gốc {expected_root}"
        )


def test_hybrid_isolation_forest_fit_save_load_and_detect(tmp_path: Path) -> None:
    generate_log_records = load_simulator_generator()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()

    train_windows: list[Any] = []
    for seed in range(1, 26):
        processed = pipeline.process_batch(
            generate_log_records(scenario="normal", count=24, seed=seed)
        )
        train_windows.extend(extractor.extract(processed, window_seconds=60))

    assert len(train_windows) >= 100
    detector = HybridAnomalyDetector().fit(train_windows)
    assert detector.is_fitted

    model_path = tmp_path / "models" / "anomaly_iforest.joblib"
    detector.save(model_path)
    assert model_path.exists()

    loaded = HybridAnomalyDetector.load(model_path)
    assert loaded.is_fitted

    # Đánh giá trên 10 seed bình thường chưa từng thấy
    test_normal_windows: list[Any] = []
    for seed in range(101, 111):
        processed = pipeline.process_batch(
            generate_log_records(scenario="normal", count=24, seed=seed)
        )
        test_normal_windows.extend(extractor.extract(processed, window_seconds=60))

    normal_events = loaded.detect(test_normal_windows)
    false_positives = sum(1 for ev in normal_events if ev.is_anomaly)
    fp_rate = false_positives / len(normal_events)
    assert fp_rate <= 0.05, f"Tỷ lệ dương tính giả quá cao: {fp_rate:.4f}"

    # Đánh giá trên đủ 4 kịch bản sự cố
    for scenario, expected_root in SCENARIO_ROOT_CAUSES.items():
        processed = pipeline.process_batch(
            generate_log_records(scenario=scenario, count=40, seed=500)
        )
        windows = extractor.extract(processed, window_seconds=60)
        events = loaded.detect(windows)
        assert all(ev.detector_mode == "hybrid" for ev in events)
        root_events = [ev for ev in events if ev.service == expected_root and ev.is_anomaly]
        assert len(root_events) >= 1, f"{scenario}: không phát hiện bất thường tại {expected_root}"
        assert all(ev.anomaly_score >= 0.55 for ev in root_events)


def test_anomaly_repository_persists_and_queries_events(tmp_path: Path) -> None:
    db_path = tmp_path / "test_anomaly_repo.db"
    cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")

    generate_log_records = load_simulator_generator()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()
    detector = HybridAnomalyDetector()

    processed = pipeline.process_batch(
        generate_log_records(scenario="db_pool_exhaustion", count=40)
    )
    windows = extractor.extract(processed, window_seconds=60)
    events = detector.detect(windows)

    engine = create_db_engine(f"sqlite:///{db_path}")
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    try:
        repo = AnomalyRepository()
        with session_scope(factory) as session:
            saved = repo.save_events(session, events, only_anomalies=True)
            assert len(saved) >= 1

        with session_scope(factory) as session:
            db_events = repo.query_events(session, service="core-database", only_anomalies=True)
            assert len(db_events) >= 1
            assert db_events[0].service == "core-database"
            assert db_events[0].is_anomaly is True
            assert db_events[0].anomaly_score >= 0.55
            assert "error_count" in db_events[0].features
    finally:
        engine.dispose()


def test_fitted_detector_does_not_flag_isolated_one_percent_error() -> None:
    generate_log_records = load_simulator_generator()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()

    train_windows: list[ServiceWindowFeatures] = []
    for seed in range(1, 21):
        processed = pipeline.process_batch(
            generate_log_records(scenario="normal", count=24, seed=seed)
        )
        train_windows.extend(extractor.extract(processed, window_seconds=60))

    detector = HybridAnomalyDetector().fit(train_windows)
    base_ts = datetime(2026, 12, 24, 9, 0, 0, tzinfo=VN_TZ)
    minor_glitch_window = ServiceWindowFeatures(
        service="query-service",
        window_start=base_ts,
        window_end=base_ts + timedelta(seconds=60),
        total_count=100,
        error_count=1,
        warn_count=0,
        error_rate=0.01,
        warn_rate=0.0,
        unique_templates=2,
        template_entropy=0.4,
        p95_latency_ms=30.0,
        template_ids=("T0001", "T0002"),
        trace_ids=(),
        first_error_at=base_ts + timedelta(seconds=10),
    )
    event = detector.score_window(minor_glitch_window)
    assert event.is_anomaly is False
    assert event.anomaly_score < 0.55


def test_fitted_detector_does_not_flag_high_load_healthy_info_window() -> None:
    generate_log_records = load_simulator_generator()
    pipeline = LogIngestionPipeline()
    extractor = WindowFeatureExtractor()

    train_windows: list[ServiceWindowFeatures] = []
    for seed in range(1, 21):
        processed = pipeline.process_batch(
            generate_log_records(scenario="normal", count=24, seed=seed)
        )
        train_windows.extend(extractor.extract(processed, window_seconds=60))

    detector = HybridAnomalyDetector().fit(train_windows)
    base_ts = datetime(2026, 12, 24, 9, 0, 0, tzinfo=VN_TZ)
    high_load_healthy = ServiceWindowFeatures(
        service="query-service",
        window_start=base_ts,
        window_end=base_ts + timedelta(seconds=60),
        total_count=200,
        error_count=0,
        warn_count=0,
        error_rate=0.0,
        warn_rate=0.0,
        unique_templates=2,
        template_entropy=0.8,
        p95_latency_ms=40.0,
        template_ids=("T0001", "T0002"),
        trace_ids=(),
        first_error_at=None,
    )
    event = detector.score_window(high_load_healthy)
    assert event.is_anomaly is False
    assert event.anomaly_score < 0.55
    assert "isolation_forest_outlier" not in event.reasons
