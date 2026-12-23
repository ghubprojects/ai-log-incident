"""Kiểm thử đơn vị cho đồ thị phụ thuộc dịch vụ (NetworkX) và khoanh vùng lỗi gốc (RCA)."""

from pathlib import Path

from app.rca_engine.topology import ServiceDependencyGraph, ServiceEdge

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _sample_graph() -> ServiceDependencyGraph:
    return ServiceDependencyGraph(
        edges=[
            ServiceEdge("api-gateway", "auth-service", "sync_http"),
            ServiceEdge("api-gateway", "query-service", "sync_http"),
            ServiceEdge("query-service", "core-database", "db_pool"),
            ServiceEdge("sync-worker", "core-database", "db_pool"),
        ]
    )


def test_direct_cascade_localization() -> None:
    graph = _sample_graph()
    result = graph.localize(["api-gateway", "query-service", "core-database"])
    assert result.root_cause_service == "core-database"
    assert result.impacted_services == ["api-gateway", "query-service"]
    assert result.blast_radius == ["api-gateway", "query-service", "sync-worker"]
    assert result.unknown_services == []


def test_multi_hop_localization_when_intermediate_service_is_quiet() -> None:
    graph = _sample_graph()
    # Ngay cả khi query-service chưa kịp ghi log lỗi,
    # core-database vẫn phải được xếp trên api-gateway.
    result = graph.localize(["api-gateway", "core-database"])
    assert result.root_cause_service == "core-database"
    assert result.root_cause_candidates == ["core-database", "api-gateway"]
    assert result.impacted_services == ["api-gateway"]


def test_unknown_services_are_isolated_from_ranking() -> None:
    graph = _sample_graph()
    result = graph.localize(["aa-unknown-typo", "api-gateway", "core-database"])
    assert result.unknown_services == ["aa-unknown-typo"]
    assert result.root_cause_service == "core-database"


def test_load_topology_from_central_yaml() -> None:
    topology_path = PROJECT_ROOT / "config" / "service_topology.yaml"
    graph = ServiceDependencyGraph.from_yaml(topology_path)
    assert len(graph.services) == 6
    assert graph.dependency_count == 6
    assert "core-database" in graph.services
