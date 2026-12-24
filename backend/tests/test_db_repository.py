"""Kiểm thử tầng CSDL (Alembic Migration, ORM Models và Repository)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import (
    IncidentModel,
    LogRecordModel,
    LogRepository,
    LogTemplateModel,
    ServiceRepository,
    create_db_engine,
    session_scope,
)
from app.ingestion import LogIngestionPipeline
from app.ingestion.normalizer import VN_TZ
from tests.conftest import PROJECT_ROOT, load_simulator_generator


def _make_alembic_config(db_path: Path) -> Config:
    cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def test_alembic_upgrade_downgrade_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "test_ailog_migration.db"
    cfg = _make_alembic_config(db_path)
    expected_tables = {
        "services",
        "log_templates",
        "log_records",
        "incidents",
        "anomaly_events",
        "incident_advices",
    }

    command.upgrade(cfg, "head")
    engine = create_db_engine(f"sqlite:///{db_path}")
    try:
        tables = set(inspect(engine).get_table_names())
        assert expected_tables.issubset(tables)
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")
    engine = create_db_engine(f"sqlite:///{db_path}")
    try:
        tables_after_down = set(inspect(engine).get_table_names())
        assert not (expected_tables & tables_after_down)
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_db_engine(f"sqlite:///{db_path}")
    try:
        tables_reup = set(inspect(engine).get_table_names())
        assert expected_tables.issubset(tables_reup)
    finally:
        engine.dispose()


def test_service_and_log_repositories_with_simulator(tmp_path: Path) -> None:
    db_path = tmp_path / "test_ailog_repo.db"
    cfg = _make_alembic_config(db_path)
    command.upgrade(cfg, "head")

    engine = create_db_engine(f"sqlite:///{db_path}")
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    try:
        svc_repo = ServiceRepository()
        log_repo = LogRepository()
        topology_file = PROJECT_ROOT / "config" / "service_topology.yaml"

        # 1. Đồng bộ dịch vụ từ topology.yaml và kiểm tra tính lũy đẳng (idempotent)
        with session_scope(factory) as session:
            synced_first = svc_repo.sync_from_topology(session, topology_file)
            synced_second = svc_repo.sync_from_topology(session, topology_file)
            services = svc_repo.list_all(session)
            assert synced_first == 6
            assert synced_second == 6
            assert len(services) == 6

        # 2. Chạy pipeline trên 120 bản ghi giả lập và lưu tập trung vào CSDL
        generate_log_records = load_simulator_generator()
        raw_records: list[dict[str, Any]] = []
        for scenario in ("normal", "db_pool_exhaustion", "auth_keystore_error"):
            raw_records.extend(generate_log_records(scenario=scenario, count=40))

        pipeline = LogIngestionPipeline()
        processed = pipeline.process_batch(raw_records)

        with session_scope(factory) as session:
            saved_rows = log_repo.save_processed_batch(session, processed)
            assert len(saved_rows) == 120

            templates = log_repo.list_templates(session)
            assert len(templates) == 12
            assert sum(tpl.occurrence_count for tpl in templates) == 120

            # Bảo đảm không lọt số CCCD 12 số hoặc khóa bí mật vào CSDL
            all_logs = log_repo.query_logs(session, limit=200)
            assert len(all_logs) == 120
            for row in all_logs:
                assert "001200" not in row.sanitized_message
                assert "sec_" not in row.sanitized_message
            for tpl in templates:
                assert "001200" not in tpl.template_pattern
                assert "sec_" not in tpl.template_pattern

            # Kiểm thử bộ lọc truy vấn theo dịch vụ, mức độ và trace_id
            db_errors = log_repo.query_logs(session, service="core-database", level="ERROR")
            assert len(db_errors) > 0
            assert all(
                item.service == "core-database" and item.level == "ERROR"
                for item in db_errors
            )

            sample_with_trace = next(item for item in all_logs if item.trace_id is not None)
            by_trace = log_repo.query_logs(session, trace_id=sample_with_trace.trace_id)
            assert len(by_trace) >= 1
            assert all(item.trace_id == sample_with_trace.trace_id for item in by_trace)

            sample_tpl: LogTemplateModel = templates[0]
            by_tpl = log_repo.query_logs(session, template_id=sample_tpl.template_id, limit=5)
            assert 1 <= len(by_tpl) <= 5
            assert all(item.template_id == sample_tpl.template_id for item in by_tpl)

        # 3. Kiểm thử lưu và truy vấn hồ sơ sự cố (IncidentModel)
        with session_scope(factory) as session:
            incident = IncidentModel(
                incident_id="INC-20261223-001",
                title="Cạn kiệt kết nối core-database",
                status="OPEN",
                severity="CRITICAL",
                error_category="DB_POOL_EXHAUSTION",
                root_cause_service="core-database",
                impacted_services=["query-service", "api-gateway"],
                blast_radius=["api-gateway", "query-service", "sync-worker"],
                suspected_cause="Truy vấn giữ khóa lâu làm đầy connection pool",
                runbook_id="SOP-001",
                anomaly_score=0.94,
                window_start=datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC),
            )
            session.add(incident)

        with session_scope(factory) as session:
            loaded = session.scalar(
                select(IncidentModel).where(IncidentModel.incident_id == "INC-20261223-001")
            )
            assert loaded is not None
            assert loaded.error_category == "DB_POOL_EXHAUSTION"
            assert loaded.root_cause_service == "core-database"
            assert loaded.impacted_services == ["query-service", "api-gateway"]
            assert loaded.blast_radius == ["api-gateway", "query-service", "sync-worker"]
            assert loaded.runbook_id == "SOP-001"
            assert session.query(LogRecordModel).count() == 120
    finally:
        engine.dispose()


def test_sqlite_template_last_seen_update_and_high_limit_query(tmp_path: Path) -> None:
    db_path = tmp_path / "test_ailog_high_limit.db"
    cfg = _make_alembic_config(db_path)
    command.upgrade(cfg, "head")

    engine = create_db_engine(f"sqlite:///{db_path}")
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    try:
        log_repo = LogRepository()
        pipeline = LogIngestionPipeline()
        t0 = datetime(2026, 12, 24, 9, 0, 0, tzinfo=VN_TZ)

        first_batch = pipeline.process_batch(
            [
                {
                    "timestamp": t0.isoformat(),
                    "service": "query-service",
                    "level": "INFO",
                    "raw_message": f"Record lookup id=00120000{i:04d} latency_ms=10",
                }
                for i in range(600)
            ]
        )
        second_batch = pipeline.process_batch(
            [
                {
                    "timestamp": (t0 + timedelta(minutes=5)).isoformat(),
                    "service": "query-service",
                    "level": "INFO",
                    "raw_message": f"Record lookup id=00120010{i:04d} latency_ms=12",
                }
                for i in range(600)
            ]
        )

        with session_scope(factory) as session:
            log_repo.save_processed_batch(session, first_batch)
        with session_scope(factory) as session:
            log_repo.save_processed_batch(session, second_batch)

        with session_scope(factory) as session:
            templates = log_repo.list_templates(session, service="query-service")
            assert len(templates) == 1
            assert templates[0].occurrence_count == 1200
            assert templates[0].last_seen_at.replace(tzinfo=VN_TZ) == t0 + timedelta(minutes=5)

            rows = log_repo.query_logs(session, limit=2000)
            assert len(rows) == 1200
            assert log_repo.count_logs(session) == 1200
            assert len(log_repo.query_logs(session, limit=10)) == 10
            assert log_repo.count_logs(session, service="query-service") == 1200
    finally:
        engine.dispose()
