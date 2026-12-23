"""Kiểm thử tích hợp tầng REST API và kỷ luật vận hành 100% Offline."""

from fastapi.testclient import TestClient

from app.main import app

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
    # Khi offline_mode=True và chưa nhúng tĩnh swagger-ui cục bộ, không được phục vụ HTML gọi CDN ngoài
    response = client.get("/api/docs")
    assert response.status_code == 404
