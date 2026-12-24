"""Kiểm thử tích hợp tầng REST API và kỷ luật vận hành 100% Offline."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services.diagnostic_service import (
    get_ingestion_pipeline,
    get_preview_ingestion_pipeline,
)

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["offline_mode"] is True
    assert len(body["registered_services"]) == 6
    assert body["dependency_count"] == 6


def test_sanitize_preview_endpoint() -> None:
    response = client.post(
        "/api/v1/logs/sanitize-preview",
        json={
            "service": "query-service",
            "level": "error",
            "raw_message": "Timeout id=001200012345 (token=secret_abc)",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["level"] == "ERROR"
    assert body["sanitized_message"] == "Timeout id=<MASKED_ID_12> (token=<MASKED_SECRET>)"
    assert body["masked_count"] == 2


def test_parse_preview_and_templates_endpoints(monkeypatch, tmp_path: Path) -> None:
    isolated_state = tmp_path / "drain3_state.bin"
    monkeypatch.setattr(settings, "drain_state_file", isolated_state)
    get_ingestion_pipeline.cache_clear()
    get_preview_ingestion_pipeline.cache_clear()
    try:
        res1 = client.post(
            "/api/v1/logs/parse-preview",
            json={
                "service": "query-service",
                "level": "info",
                "raw_message": (
                    "Record lookup id=001200012345 cache_hit=true "
                    "latency_ms=24 trace_id=tr-100001"
                ),
            },
        )
        assert res1.status_code == 200
        body1 = res1.json()
        assert body1["masked_count"] == 1
        assert "<MASKED_ID_12>" in body1["sanitized_message"]
        assert body1["trace_id"] == "tr-100001"
        assert body1["template_occurrence_count"] == 1
        assert body1["attributes"]["latency_ms"] == 24
        assert body1["attributes"]["cache_hit"] is True

        res2 = client.post(
            "/api/v1/logs/parse-preview",
            json={
                "service": "query-service",
                "level": "info",
                "raw_message": (
                    "Record lookup id=001200999888 cache_hit=true "
                    "latency_ms=57 trace_id=tr-200002"
                ),
            },
        )
        assert res2.status_code == 200
        body2 = res2.json()
        assert body2["template_id"] == body1["template_id"]
        assert body2["template_pattern"] == body1["template_pattern"]
        assert body2["template_occurrence_count"] == 2

        tpl_res = client.get("/api/v1/logs/templates")
        assert tpl_res.status_code == 200
        templates = tpl_res.json()
        assert len(templates) == 1
        assert templates[0]["template_id"] == body1["template_id"]
        assert templates[0]["occurrence_count"] == 2
        assert not isolated_state.exists()
        assert len(get_ingestion_pipeline().list_templates()) == 0
    finally:
        get_preview_ingestion_pipeline.cache_clear()
        get_ingestion_pipeline.cache_clear()


def test_rca_localize_preview_endpoint() -> None:
    response = client.post(
        "/api/v1/rca/localize-preview",
        json={"anomalous_services": ["api-gateway", "core-database", "unknown-svc"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["root_cause_service"] == "core-database"
    assert body["impacted_services"] == ["api-gateway"]
    assert "sync-worker" in body["blast_radius"]
    assert body["unknown_services"] == ["unknown-svc"]


def test_external_cdn_swagger_disabled_in_offline_mode() -> None:
    # Khi offline_mode=True và chưa nhúng tĩnh swagger-ui cục bộ,
    # không được phục vụ HTML gọi CDN ngoài.
    response = client.get("/api/docs")
    assert response.status_code == 404


def test_storage_health_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.diagnostic_service.check_database_health",
        lambda: (True, "ok"),
    )
    monkeypatch.setattr(
        "app.cache.window_store.SlidingWindowStore.ping",
        lambda self: (True, "ok"),
    )
    response = client.get("/api/v1/system/storage-health")
    assert response.status_code == 200
    assert response.json() == {
        "database_connected": True,
        "database_detail": "ok",
        "redis_connected": True,
        "redis_detail": "ok",
    }

    monkeypatch.setattr(
        "app.services.diagnostic_service.check_database_health",
        lambda: (False, "postgresql://secret:pass@db:5432 failed"),
    )
    monkeypatch.setattr(
        "app.cache.window_store.SlidingWindowStore.ping",
        lambda self: (False, "redis://:secret@cache:6379 timeout"),
    )
    fail_res = client.get("/api/v1/system/storage-health")
    assert fail_res.status_code == 200
    fail_body = fail_res.json()
    assert fail_body == {
        "database_connected": False,
        "database_detail": "unavailable",
        "redis_connected": False,
        "redis_detail": "unavailable",
    }


def test_dashboard_and_static_assets_served_offline() -> None:
    index_res = client.get("/")
    assert index_res.status_code == 200
    assert "/static/css/dashboard.css" in index_res.text
    assert "/static/js/dashboard.js" in index_res.text
    assert "http://" not in index_res.text
    assert "https://" not in index_res.text

    css_res = client.get("/static/css/dashboard.css")
    assert css_res.status_code == 200
    assert "http://" not in css_res.text
    assert "https://" not in css_res.text

    js_res = client.get("/static/js/dashboard.js")
    assert js_res.status_code == 200
    assert "http://" not in js_res.text
    assert "https://" not in js_res.text
    assert "innerHTML" not in js_res.text
