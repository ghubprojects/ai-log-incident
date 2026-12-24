"""Kiểm thử tích hợp REST API tư vấn AI bất đồng bộ (RAG + Local LLM)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.cache import SlidingWindowStore
from app.db import (
    AnomalyRepository,
    IncidentAdviceRepository,
    IncidentRepository,
    LogRepository,
    create_db_engine,
    get_db_session,
    session_scope,
)
from app.db.base import vn_now
from app.ingestion import LogIngestionPipeline, LogTemplateMiner
from app.llm_advisor import AdvisorConfig, KnowledgeRetriever, LocalAdvisorEngine
from app.main import app
from app.ml_engine import ErrorClassifier, HybridAnomalyDetector, WindowFeatureExtractor
from app.rca_engine import (
    MultiSignalRootCauseLocalizer,
    RunbookCatalog,
    ServiceDependencyGraph,
)
from app.services.advisor_service import IncidentAdvisorService, get_advisor_service
from app.services.incident_service import IncidentAnalysisService, get_incident_service
from app.services.log_service import LogIngestionService, get_log_service
from tests.conftest import PROJECT_ROOT, InMemoryRedis, load_simulator_generator

client = TestClient(app)


class _StubGGUFBackend:
    @property
    def model_name(self) -> str:
        return "mock-qwen2.5-1.5b.gguf"

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> str:
        return (
            "1. Tóm tắt sự cố:\n"
            "Cạn kiệt pool kết nối core-database khiến query-service quá tải [SOP-001#sec-1].\n\n"
            "2. Phân tích nguyên nhân gốc & lan truyền:\n"
            "Truy vấn giữ khóa lâu trên core-database gây lỗi dây chuyền tới api-gateway "
            "[SOP-001#sec-2].\n\n"
            "3. Các bước kiểm tra và khắc phục ưu tiên:\n"
            "1. Kiểm tra pg_stat_activity để tìm phiên đang treo [SOP-001#sec-3].\n"
            "2. Thu hồi phiên giữ khóa quá lâu và giới hạn pool sync-worker [SOP-001#sec-3].\n"
        )


def _setup_advisor_env(
    tmp_path: Path,
    *,
    backend: Any = None,
) -> tuple[
    Any,
    sessionmaker[Session],
    LogIngestionService,
    IncidentAnalysisService,
    IncidentAdvisorService,
]:
    db_path = tmp_path / "test_advisor_api.db"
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
    retriever = KnowledgeRetriever(PROJECT_ROOT / "knowledge_base")

    log_service = LogIngestionService(
        pipeline=LogIngestionPipeline(
            template_miner=LogTemplateMiner(state_file=tmp_path / "drain3_state.bin")
        ),
        log_repository=LogRepository(),
        window_store=SlidingWindowStore(redis_client=InMemoryRedis()),
    )
    incident_service = IncidentAnalysisService(
        log_repository=LogRepository(),
        anomaly_repository=AnomalyRepository(),
        incident_repository=IncidentRepository(),
        feature_extractor=WindowFeatureExtractor(),
        anomaly_detector=HybridAnomalyDetector(),
        error_classifier=ErrorClassifier(),
        localizer=MultiSignalRootCauseLocalizer(graph=graph, runbook_catalog=catalog),
        advice_repository=IncidentAdviceRepository(),
    )
    advisor_engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(
            enabled=True,
            model_file=tmp_path / "models" / "missing.gguf",
            timeout_seconds=2.0,
        ),
        backend=backend,
    )
    advisor_service = IncidentAdvisorService(
        incident_repository=IncidentRepository(),
        log_repository=LogRepository(),
        advice_repository=IncidentAdviceRepository(),
        advisor_engine=advisor_engine,
        session_factory=factory,
    )
    return engine, factory, log_service, incident_service, advisor_service


def test_advisor_status_endpoint() -> None:
    res = client.get("/api/v1/advisor/status")
    assert res.status_code == 200
    body = res.json()
    assert body["active_mode"] in {"structured_fallback", "local_gguf"}
    assert body["knowledge_documents"] >= 7
    assert body["knowledge_chunks"] >= 20


def test_async_advise_cache_force_refresh_and_incident_detail(tmp_path: Path) -> None:
    engine, factory, log_service, incident_service, advisor_service = _setup_advisor_env(tmp_path)
    generate_log_records = load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    app.dependency_overrides[get_advisor_service] = lambda: advisor_service
    try:
        records = generate_log_records(scenario="db_pool_exhaustion", count=40, seed=42)
        assert client.post("/api/v1/logs/ingest", json={"records": records}).status_code == 201
        run_res = client.post("/api/v1/analysis/run", json={"lookback_minutes": 60})
        assert run_res.status_code == 200
        incident_id = run_res.json()["incidents"][0]["incident_id"]

        not_generated = client.get(f"/api/v1/incidents/{incident_id}/advice")
        assert not_generated.status_code == 404

        advise_res = client.post(f"/api/v1/incidents/{incident_id}/advise")
        assert advise_res.status_code == 202
        enqueued = advise_res.json()
        assert enqueued["status"] == "PENDING"
        assert enqueued["cached"] is False
        first_advice_id = enqueued["id"]

        get_res = client.get(f"/api/v1/incidents/{incident_id}/advice")
        assert get_res.status_code == 200
        completed = get_res.json()
        assert completed["id"] == first_advice_id
        assert completed["status"] == "COMPLETED"
        assert completed["advisor_mode"] == "structured_fallback"
        assert any(cit["doc_id"] == "SOP-001" for cit in completed["citations"])
        assert len(completed["recommended_steps"]) >= 3

        detail_res = client.get(f"/api/v1/incidents/{incident_id}")
        assert detail_res.status_code == 200
        latest = detail_res.json()["latest_advice"]
        assert latest is not None
        assert latest["id"] == first_advice_id
        assert latest["status"] == "COMPLETED"

        cached_res = client.post(f"/api/v1/incidents/{incident_id}/advise")
        assert cached_res.status_code == 200
        assert cached_res.json()["id"] == first_advice_id
        assert cached_res.json()["cached"] is True

        refresh_res = client.post(
            f"/api/v1/incidents/{incident_id}/advise",
            json={"force_refresh": True, "top_k": 3},
        )
        assert refresh_res.status_code == 202
        refreshed = refresh_res.json()
        assert refreshed["cached"] is False
        assert refreshed["id"] > first_advice_id

        latest_after = client.get(f"/api/v1/incidents/{incident_id}/advice")
        assert latest_after.status_code == 200
        assert latest_after.json()["id"] == refreshed["id"]
        assert latest_after.json()["status"] == "COMPLETED"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_async_advise_with_stub_local_gguf_backend(tmp_path: Path) -> None:
    engine, factory, log_service, incident_service, advisor_service = _setup_advisor_env(
        tmp_path, backend=_StubGGUFBackend()
    )
    generate_log_records = load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    app.dependency_overrides[get_advisor_service] = lambda: advisor_service
    try:
        records = generate_log_records(scenario="db_pool_exhaustion", count=40, seed=42)
        assert client.post("/api/v1/logs/ingest", json={"records": records}).status_code == 201
        incident_id = client.post("/api/v1/analysis/run", json={}).json()["incidents"][0][
            "incident_id"
        ]

        assert client.post(f"/api/v1/incidents/{incident_id}/advise").status_code == 202
        res = client.get(f"/api/v1/incidents/{incident_id}/advice")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "COMPLETED"
        assert body["advisor_mode"] == "local_gguf"
        assert body["model_name"] == "mock-qwen2.5-1.5b.gguf"
        assert len(body["recommended_steps"]) == 2
        assert "[SOP-001#sec-3]" in body["recommended_steps"][0]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_advisor_endpoints_404_and_503_handling(tmp_path: Path) -> None:
    class _FailingSession:
        def scalar(self, *args: Any, **kwargs: Any) -> Any:
            raise OperationalError("SELECT 1", {}, Exception("DB offline"))

        def scalars(self, *args: Any, **kwargs: Any) -> Any:
            raise OperationalError("SELECT 1", {}, Exception("DB offline"))

        def rollback(self) -> None:
            return None

    engine, factory, _log_svc, _inc_svc, advisor_service = _setup_advisor_env(tmp_path)

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_advisor_service] = lambda: advisor_service
    try:
        assert client.post("/api/v1/incidents/INC-99999999-999/advise").status_code == 404
        assert client.get("/api/v1/incidents/INC-99999999-999/advice").status_code == 404

        app.dependency_overrides[get_db_session] = lambda: _FailingSession()
        assert client.post("/api/v1/incidents/INC-20261224-001/advise").status_code == 503
        assert client.get("/api/v1/incidents/INC-20261224-001/advice").status_code == 503
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_stale_pending_advice_auto_recovers_on_requeue(tmp_path: Path) -> None:
    engine, factory, log_service, incident_service, advisor_service = _setup_advisor_env(tmp_path)
    advisor_service._pending_stale_seconds = 30.0
    generate_log_records = load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    app.dependency_overrides[get_advisor_service] = lambda: advisor_service
    try:
        records = generate_log_records(scenario="db_pool_exhaustion", count=40, seed=42)
        assert client.post("/api/v1/logs/ingest", json={"records": records}).status_code == 201
        incident_id = client.post("/api/v1/analysis/run", json={}).json()["incidents"][0][
            "incident_id"
        ]

        advice_repo = IncidentAdviceRepository()
        with session_scope(factory) as session:
            stale_row = advice_repo.create_pending(
                session,
                incident_id=incident_id,
                advisor_mode="local_gguf",
                model_name="qwen2.5-1.5b-instruct-q4_k_m.gguf",
            )
            stale_time = vn_now() - timedelta(minutes=5)
            stale_row.created_at = stale_time
            stale_row.updated_at = stale_time
            stale_id = stale_row.id

        requeue_res = client.post(f"/api/v1/incidents/{incident_id}/advise")
        assert requeue_res.status_code == 202
        requeued = requeue_res.json()
        assert requeued["id"] > stale_id
        assert requeued["cached"] is False

        with session_scope(factory) as session:
            old_row = advice_repo.get_by_id(session, stale_id)
            assert old_row is not None
            assert old_row.status == "FAILED"
            assert old_row.error_message is not None

        latest_res = client.get(f"/api/v1/incidents/{incident_id}/advice")
        assert latest_res.status_code == 200
        assert latest_res.json()["id"] == requeued["id"]
        assert latest_res.json()["status"] == "COMPLETED"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_sse_stream_advise_persists_and_serves_cached_result(tmp_path: Path) -> None:
    class _StreamingStubBackend(_StubGGUFBackend):
        def generate_stream(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ) -> Iterator[str]:
            yield "1. Tóm tắt sự cố:\n"
            yield "Cạn kiệt pool core-database [SOP-001#sec-1].\n\n"
            yield "2. Phân tích nguyên nhân gốc & lan truyền:\n"
            yield "Nghẽn lan truyền tới api-gateway [SOP-001#sec-2].\n\n"
            yield "3. Các bước kiểm tra và khắc phục ưu tiên:\n"
            yield "1. Kiểm tra pg_stat_activity [SOP-001#sec-3].\n"

    engine, factory, log_service, incident_service, advisor_service = _setup_advisor_env(
        tmp_path, backend=_StreamingStubBackend()
    )
    generate_log_records = load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    app.dependency_overrides[get_advisor_service] = lambda: advisor_service
    try:
        assert client.get("/api/v1/incidents/INC-99999999-999/advise/stream").status_code == 404

        records = generate_log_records(scenario="db_pool_exhaustion", count=40, seed=42)
        assert client.post("/api/v1/logs/ingest", json={"records": records}).status_code == 201
        incident_id = client.post("/api/v1/analysis/run", json={}).json()["incidents"][0][
            "incident_id"
        ]

        def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
            parsed: list[tuple[str, dict[str, Any]]] = []
            for block in raw_text.strip().split("\n\n"):
                ev_name = ""
                ev_data = ""
                for line in block.splitlines():
                    if line.startswith("event: "):
                        ev_name = line[7:].strip()
                    elif line.startswith("data: "):
                        ev_data = line[6:].strip()
                if ev_name and ev_data:
                    parsed.append((ev_name, json.loads(ev_data)))
            return parsed

        res = client.get(f"/api/v1/incidents/{incident_id}/advise/stream")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")

        events = _parse_sse(res.text)
        names = [name for name, _ in events]
        assert "start" in names
        assert "chunk" in names
        assert names[-1] == "done"
        done_payload = events[-1][1]
        assert done_payload["status"] == "COMPLETED"
        assert done_payload["advisor_mode"] == "local_gguf"
        assert done_payload["cached"] is False

        cached_res = client.get(f"/api/v1/incidents/{incident_id}/advise/stream")
        assert cached_res.status_code == 200
        cached_events = _parse_sse(cached_res.text)
        assert len(cached_events) == 1
        assert cached_events[0][0] == "done"
        assert cached_events[0][1]["id"] == done_payload["id"]
        assert cached_events[0][1]["cached"] is True
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_stream_advice_marks_failed_on_early_client_disconnect(tmp_path: Path) -> None:
    class _DisconnectStubBackend(_StubGGUFBackend):
        def generate_stream(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ) -> Iterator[str]:
            yield "1. Tóm tắt sự cố:\n"
            yield "Đoạn đầu chưa hoàn tất..."

    engine, factory, log_service, incident_service, advisor_service = _setup_advisor_env(
        tmp_path, backend=_DisconnectStubBackend()
    )
    generate_log_records = load_simulator_generator()

    def _override_session() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_log_service] = lambda: log_service
    app.dependency_overrides[get_incident_service] = lambda: incident_service
    app.dependency_overrides[get_advisor_service] = lambda: advisor_service
    try:
        records = generate_log_records(scenario="db_pool_exhaustion", count=40, seed=42)
        assert client.post("/api/v1/logs/ingest", json={"records": records}).status_code == 201
        incident_id = client.post("/api/v1/analysis/run", json={}).json()["incidents"][0][
            "incident_id"
        ]

        with factory() as session:
            found, stream_iter = advisor_service.stream_advice(session, incident_id)
            assert found is True
            assert stream_iter is not None
            first_ev, _ = next(stream_iter)
            assert first_ev == "start"
            stream_iter.close()

        with factory() as session:
            latest = IncidentAdviceRepository().get_latest_for_incident(session, incident_id)
            assert latest is not None
            assert latest.status == "FAILED"
            assert latest.error_message is not None
            assert "ngắt" in latest.error_message
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
