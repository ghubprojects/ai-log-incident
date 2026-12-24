"""Kiểm thử tích hợp cho Multi-Signal RCA, RunbookCatalog và API sự cố."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.cache import SlidingWindowStore
from app.db import (
    AnomalyRepository,
    IncidentRepository,
    LogRepository,
    create_db_engine,
    get_db_session,
)
from app.ingestion import LogIngestionPipeline, LogTemplateMiner
from app.ingestion.normalizer import VN_TZ
from app.main import app
from app.ml_engine import (
    AnomalyEvent,
    CorrelatedCluster,
    ErrorCategory,
    ErrorClassification,
    ErrorClassifier,
    HybridAnomalyDetector,
    ServiceWindowFeatures,
    WindowFeatureExtractor,
)
from app.rca_engine import (
    MultiSignalRootCauseLocalizer,
    RunbookCatalog,
    ServiceDependencyGraph,
)
from app.services.incident_service import IncidentAnalysisService, get_incident_service
from app.services.log_service import LogIngestionService, get_log_service

PROJECT_ROOT = Path(__file__).resolve().parents[2]
client = TestClient(app)


class _InMemoryPipeline:
    def __init__(self, store: _InMemoryRedis) -> None:
        self._store = store
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def hincrby(self, key: str, field: str, amount: int = 1) -> _InMemoryPipeline:
        self._ops.append(("hincrby", (key, field, amount)))
        return self

    def sadd(self, key: str, member: str) -> _InMemoryPipeline:
        self._ops.append(("sadd", (key, member)))
        return self

    def expire(self, key: str, ttl: int) -> _InMemoryPipeline:
        self._ops.append(("expire", (key, ttl)))
        return self

    def hgetall(self, key: str) -> _InMemoryPipeline:
        self._ops.append(("hgetall", (key,)))
        return self

    def smembers(self, key: str) -> _InMemoryPipeline:
        self._ops.append(("smembers", (key,)))
        return self

    def execute(self) -> list[Any]:
        results = [getattr(self._store, name)(*args) for name, args in self._ops]
        self._ops.clear()
        return results


class _InMemoryRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self) -> _InMemoryPipeline:
        return _InMemoryPipeline(self)

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        bucket = self.hashes.setdefault(key, {})
        val = int(bucket.get(field, "0")) + amount
        bucket[field] = str(val)
        return val

    def sadd(self, key: str, member: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.add(member)
        return len(bucket) - before

    def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def ping(self) -> bool:
        return True


def _load_simulator_generator():
    script_path = PROJECT_ROOT / "simulator" / "generate_logs.py"
    spec = importlib.util.spec_from_file_location("simulator_generate_logs", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate_log_records


def _setup_test_environment(tmp_path: Path):
    db_path = tmp_path / "test_incidents.db"
    cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")

    engine = create_db_engine(f"sqlite:///{db_path}")
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    graph = ServiceDependencyGraph.from_yaml(PROJECT_ROOT / "config" / "service_topology.yaml")
    catalog = RunbookCatalog(PROJECT_ROOT / "knowledge_base" / "runbooks")

    log_service = LogIngestionService(
        pipeline=LogIngestionPipeline(
            template_miner=LogTemplateMiner(state_file=tmp_path / "drain3_state.bin")
        ),
        log_repository=LogRepository(),
        window_store=SlidingWindowStore(redis_client=_InMemoryRedis()),
    )
    incident_service = IncidentAnalysisService(
        log_repository=LogRepository(),
        anomaly_repository=AnomalyRepository(),
        incident_repository=IncidentRepository(),
        feature_extractor=WindowFeatureExtractor(),
        anomaly_detector=HybridAnomalyDetector(),
        error_classifier=ErrorClassifier(),
        localizer=MultiSignalRootCauseLocalizer(graph=graph, runbook_catalog=catalog),
    )
    return engine, factory, log_service, incident_service


def test_multi_signal_localizer_breaks_tie_with_temporal_and_anomaly_signals() -> None:
    graph = ServiceDependencyGraph.from_yaml(PROJECT_ROOT / "config" / "service_topology.yaml")
    localizer = MultiSignalRootCauseLocalizer(
        graph=graph,
        runbook_catalog=RunbookCatalog(PROJECT_ROOT / "knowledge_base" / "runbooks"),
    )

    t0 = datetime(2026, 12, 24, 9, 0, 0, tzinfo=VN_TZ)

    def _ev(svc: str, offset_sec: int, score: float) -> AnomalyEvent:
        feat = ServiceWindowFeatures(
            service=svc,
            window_start=t0,
            window_end=t0 + timedelta(seconds=60),
            total_count=10,
            error_count=6,
            warn_count=0,
            error_rate=0.6,
            warn_rate=0.0,
            unique_templates=1,
            template_entropy=0.0,
            p95_latency_ms=1500.0,
            template_ids=("T0001",),
            trace_ids=(),
            first_error_at=t0 + timedelta(seconds=offset_sec),
        )
        return AnomalyEvent(
            service=svc,
            window_start=t0,
            window_end=t0 + timedelta(seconds=60),
            anomaly_score=score,
            is_anomaly=True,
            detector_mode="hybrid",
            reasons=("error_rate_spike",),
            features=feat,
        )

    # Cả core-database và redis-cache đều ở đáy đồ thị (0 descendants lỗi),
    # nhưng redis-cache phát sinh sớm hơn và có anomaly_score cao hơn.
    cluster = CorrelatedCluster(
        cluster_index=1,
        window_start=t0,
        window_end=t0 + timedelta(seconds=60),
        anomalous_services=("api-gateway", "core-database", "redis-cache"),
        service_first_seen={
            "redis-cache": t0 + timedelta(seconds=1),
            "core-database": t0 + timedelta(seconds=20),
            "api-gateway": t0 + timedelta(seconds=25),
        },
        service_peak_scores={
            "redis-cache": 0.96,
            "core-database": 0.65,
            "api-gateway": 0.72,
        },
        max_anomaly_score=0.96,
        shared_trace_ids=(),
        all_trace_ids=(),
        template_ids=("T0001",),
        events=(
            _ev("redis-cache", 1, 0.96),
            _ev("core-database", 20, 0.65),
            _ev("api-gateway", 25, 0.72),
        ),
    )
    classification = ErrorClassification(
        error_category=ErrorCategory.RESOURCE_SATURATION,
        confidence=0.92,
        classifier_mode="rule_based",
        matched_signals=("maxmemory",),
        scores={ErrorCategory.RESOURCE_SATURATION.value: 1.0},
    )

    result = localizer.analyze(cluster, classification)
    assert result.root_cause_service == "redis-cache"
    assert result.root_cause_candidates[0].service == "redis-cache"
    assert result.runbook_id == "SOP-003"


def test_runbook_catalog_loads_and_matches_all_four_sops() -> None:
    catalog = RunbookCatalog(PROJECT_ROOT / "knowledge_base" / "runbooks")
    all_sops = catalog.list_all()
    assert [item.runbook_id for item in all_sops] == ["SOP-001", "SOP-002", "SOP-003", "SOP-004"]

    expected = [
        ("DB_POOL_EXHAUSTION", "core-database", "SOP-001"),
        ("AUTH_FAILURE", "auth-service", "SOP-002"),
        ("RESOURCE_SATURATION", "redis-cache", "SOP-003"),
        ("UPSTREAM_TIMEOUT", "query-service", "SOP-004"),
    ]
    for category, svc, sop_id in expected:
        matched = catalog.match(error_category=category, root_cause_service=svc)
        assert matched is not None
        assert matched.runbook_id == sop_id
        assert len(matched.summary_steps) >= 3


@pytest.mark.parametrize(
    ("scenario", "expected_root", "expected_cat", "expected_sop"),
    [
        ("db_pool_exhaustion", "core-database", "DB_POOL_EXHAUSTION", "SOP-001"),
        ("auth_keystore_error", "auth-service", "AUTH_FAILURE", "SOP-002"),
        ("redis_oom_eviction", "redis-cache", "RESOURCE_SATURATION", "SOP-003"),
        ("query_upstream_timeout", "query-service", "UPSTREAM_TIMEOUT", "SOP-004"),
    ],
)
def test_end_to_end_ingest_and_analysis_across_all_four_scenarios(
    tmp_path: Path,
    scenario: str,
    expected_root: str,
    expected_cat: str,
    expected_sop: str,
) -> None:
    engine, factory, log_service, incident_service = _setup_test_environment(tmp_path)
    generate_log_records = _load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    try:
        records = generate_log_records(scenario=scenario, count=40, seed=42)
        ingest_res = client.post("/api/v1/logs/ingest", json={"records": records})
        assert ingest_res.status_code == 201

        run_res = client.post("/api/v1/analysis/run", json={"lookback_minutes": 60})
        assert run_res.status_code == 200
        body = run_res.json()
        assert body["logs_analyzed"] == 40
        assert body["incidents_created"] == 1
        assert body["incidents_updated"] == 0

        inc = body["incidents"][0]
        assert inc["root_cause_service"] == expected_root
        assert inc["error_category"] == expected_cat
        assert inc["runbook_id"] == expected_sop
        assert inc["status"] == "OPEN"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_incident_deduplication_detail_status_transition_and_topology_api(
    tmp_path: Path,
) -> None:
    engine, factory, log_service, incident_service = _setup_test_environment(tmp_path)
    generate_log_records = _load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    try:
        records = generate_log_records(scenario="db_pool_exhaustion", count=40, seed=42)
        assert client.post("/api/v1/logs/ingest", json={"records": records}).status_code == 201

        first_run = client.post("/api/v1/analysis/run", json={"lookback_minutes": 60})
        assert first_run.status_code == 200
        assert first_run.json()["incidents_created"] == 1
        incident_id = first_run.json()["incidents"][0]["incident_id"]
        assert incident_id.startswith("INC-")

        # Chạy lặp lại phân tích: phải gộp vào ca đang mở và không nhân bản anomaly_events
        second_run = client.post("/api/v1/analysis/run", json={"lookback_minutes": 60})
        assert second_run.status_code == 200
        assert second_run.json()["incidents_created"] == 0
        assert second_run.json()["incidents_updated"] == 1

        list_res = client.get("/api/v1/incidents")
        assert list_res.status_code == 200
        assert len(list_res.json()) == 1

        detail_res = client.get(f"/api/v1/incidents/{incident_id}")
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert detail["incident_id"] == incident_id
        assert len(detail["anomaly_events"]) == first_run.json()["anomalies_detected"]
        assert detail["runbook"] is not None
        assert detail["runbook"]["runbook_id"] == "SOP-001"
        assert "pg_stat_activity" in detail["runbook"]["content"]

        inv_res = client.patch(
            f"/api/v1/incidents/{incident_id}/status",
            json={"status": "INVESTIGATING"},
        )
        assert inv_res.status_code == 200
        assert inv_res.json()["status"] == "INVESTIGATING"

        res_done = client.patch(
            f"/api/v1/incidents/{incident_id}/status",
            json={"status": "RESOLVED"},
        )
        assert res_done.status_code == 200
        assert res_done.json()["status"] == "RESOLVED"

        not_found = client.get("/api/v1/incidents/INC-99999999-999")
        assert not_found.status_code == 404

        topo_res = client.get("/api/v1/topology")
        assert topo_res.status_code == 200
        topo = topo_res.json()
        assert len(topo["nodes"]) == 6
        assert len(topo["edges"]) == 6
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
