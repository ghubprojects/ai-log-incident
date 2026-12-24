"""Phân hệ 3: Đồ thị phụ thuộc dịch vụ (NetworkX) & Khoanh vùng dịch vụ gây lỗi gốc (RCA)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import networkx as nx
import yaml


@dataclass(frozen=True)
class ServiceNode:
    """Thông tin định danh một dịch vụ trong sơ đồ kiến trúc hệ thống."""

    name: str
    tier: str = "application"
    description: str = ""


@dataclass(frozen=True)
class ServiceEdge:
    """Quan hệ phụ thuộc có hướng: `caller` gọi sang `callee`."""

    caller: str
    callee: str
    dependency_type: str = "sync_http"


@dataclass(frozen=True)
class LocalizationResult:
    """Kết quả khoanh vùng dịch vụ gây lỗi gốc và phạm vi ảnh hưởng dây chuyền."""

    anomalous_services: list[str]
    unknown_services: list[str]
    root_cause_candidates: list[str]
    root_cause_service: str | None
    impacted_services: list[str]
    blast_radius: list[str]


class ServiceDependencyGraph:
    """Quản lý đồ thị phụ thuộc dịch vụ bằng NetworkX để suy luận lỗi gốc và phạm vi lan truyền."""

    def __init__(
        self,
        edges: Iterable[ServiceEdge] | None = None,
        nodes: Iterable[ServiceNode] | None = None,
    ) -> None:
        self._graph: nx.DiGraph = nx.DiGraph()
        for node in nodes or []:
            self.add_service(node)
        for edge in edges or []:
            self.add_dependency(edge.caller, edge.callee, edge.dependency_type)

    @classmethod
    def from_yaml(cls, topology_path: Path) -> ServiceDependencyGraph:
        """Nạp sơ đồ phụ thuộc dịch vụ chuẩn từ tệp cấu hình YAML."""
        with topology_path.open("r", encoding="utf-8") as fp:
            raw = yaml.safe_load(fp) or {}

        nodes = [
            ServiceNode(
                name=item["name"],
                tier=item.get("tier", "application"),
                description=item.get("description", ""),
            )
            for item in raw.get("services", [])
        ]
        edges = [
            ServiceEdge(
                caller=item["caller"],
                callee=item["callee"],
                dependency_type=item.get("dependency_type", "sync_http"),
            )
            for item in raw.get("dependencies", [])
        ]
        return cls(edges=edges, nodes=nodes)

    def add_service(self, node: ServiceNode) -> None:
        """Đăng ký một nút dịch vụ vào đồ thị phụ thuộc."""
        self._graph.add_node(node.name, tier=node.tier, description=node.description)

    def add_dependency(
        self,
        caller: str,
        callee: str,
        dependency_type: str = "sync_http",
    ) -> None:
        """Ghi nhận quan hệ: `caller` gọi `callee` (lỗi tại `callee` lan sang `caller`)."""
        if caller not in self._graph:
            self._graph.add_node(caller, tier="application", description="")
        if callee not in self._graph:
            self._graph.add_node(callee, tier="application", description="")
        self._graph.add_edge(caller, callee, dependency_type=dependency_type)

    @property
    def services(self) -> list[str]:
        """Danh sách toàn bộ dịch vụ đã đăng ký trong sơ đồ."""
        return sorted(self._graph.nodes())

    @property
    def dependency_count(self) -> int:
        """Tổng số cạnh phụ thuộc giữa các dịch vụ."""
        return int(self._graph.number_of_edges())

    def get_nodes(self) -> list[ServiceNode]:
        """Lấy danh sách toàn bộ nút dịch vụ cùng siêu dữ liệu từ đồ thị."""
        nodes = [
            ServiceNode(
                name=str(name),
                tier=str(attrs.get("tier", "application")),
                description=str(attrs.get("description", "")),
            )
            for name, attrs in self._graph.nodes(data=True)
        ]
        nodes.sort(key=lambda item: item.name)
        return nodes

    def get_edges(self) -> list[ServiceEdge]:
        """Lấy danh sách toàn bộ cạnh phụ thuộc có hướng từ đồ thị."""
        edges = [
            ServiceEdge(
                caller=str(caller),
                callee=str(callee),
                dependency_type=str(attrs.get("dependency_type", "sync_http")),
            )
            for caller, callee, attrs in self._graph.edges(data=True)
        ]
        edges.sort(key=lambda item: (item.caller, item.callee))
        return edges

    def get_descendants(self, service: str) -> set[str]:
        """Trả về tập các dịch vụ hạ nguồn mà `service` phụ thuộc trực tiếp hoặc bắc cầu."""
        if service not in self._graph:
            return set()
        return set(nx.descendants(self._graph, service))

    def get_ancestors(self, service: str) -> set[str]:
        """Trả về tập các dịch vụ thượng nguồn phụ thuộc trực tiếp hoặc bắc cầu vào `service`."""
        if service not in self._graph:
            return set()
        return set(nx.ancestors(self._graph, service))

    def get_blast_radius(self, root_cause_service: str) -> list[str]:
        """Xác định toàn bộ dịch vụ thượng nguồn có nguy cơ bị ảnh hưởng (Blast Radius)."""
        if root_cause_service not in self._graph:
            return []
        return sorted(nx.ancestors(self._graph, root_cause_service))

    def rank_root_cause_candidates(self, anomalous_services: Iterable[str]) -> list[str]:
        """Xếp hạng dịch vụ nghi ngờ gây lỗi gốc dựa trên phụ thuộc bắc cầu đa tầng.

        Tiêu chí ưu tiên:
        1. Số dịch vụ hạ nguồn (bắc cầu) cũng đang lỗi là ít nhất (0 = đáy chuỗi lan truyền).
        2. Số dịch vụ thượng nguồn đang lỗi được giải thích bởi dịch vụ này là nhiều nhất.
        3. Độ sâu vị trí hạ tầng lớn hơn (nhiều dịch vụ thượng nguồn phụ thuộc hơn).
        4. Thứ tự tên dịch vụ cố định (deterministic tie-breaker).
        """
        known_anomalous = {svc for svc in anomalous_services if svc in self._graph}
        scored: list[tuple[int, int, int, str]] = []

        for svc in known_anomalous:
            anomalous_descendants = nx.descendants(self._graph, svc) & known_anomalous
            all_ancestors = nx.ancestors(self._graph, svc)
            explained_anomalous_callers = all_ancestors & known_anomalous
            scored.append(
                (
                    len(anomalous_descendants),
                    -len(explained_anomalous_callers),
                    -len(all_ancestors),
                    svc,
                )
            )

        scored.sort()
        return [svc for _, _, _, svc in scored]

    def localize(self, anomalous_services: Iterable[str]) -> LocalizationResult:
        """Khoanh vùng dịch vụ gây lỗi gốc, tách bạch dịch vụ đã lỗi và phạm vi tiềm tàng."""
        normalized = {svc.strip() for svc in anomalous_services if svc and svc.strip()}
        known = sorted(svc for svc in normalized if svc in self._graph)
        unknown = sorted(svc for svc in normalized if svc not in self._graph)

        candidates = self.rank_root_cause_candidates(known)
        root_cause = candidates[0] if candidates else None
        blast_radius = self.get_blast_radius(root_cause) if root_cause else []
        known_set = set(known)
        impacted = [svc for svc in blast_radius if svc in known_set]

        return LocalizationResult(
            anomalous_services=known,
            unknown_services=unknown,
            root_cause_candidates=candidates,
            root_cause_service=root_cause,
            impacted_services=impacted,
            blast_radius=blast_radius,
        )
