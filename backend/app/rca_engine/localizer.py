"""Phân hệ 3: Khoanh vùng lỗi gốc đa tín hiệu và đối sánh quy trình xử lý chuẩn (SOP)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.ml_engine.error_classifier import ErrorCategory, ErrorClassification
from app.ml_engine.event_correlator import CorrelatedCluster
from app.rca_engine.topology import ServiceDependencyGraph


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class RunbookInfo:
    """Thông tin quy trình xử lý sự cố chuẩn (SOP) nạp từ kho nội bộ."""

    runbook_id: str
    title: str
    file_name: str
    error_category: str | None
    root_cause_service: str | None
    summary_steps: tuple[str, ...]
    content: str


class RunbookCatalog:
    """Quản lý và đối sánh tài liệu quy trình xử lý sự cố chuẩn trong `knowledge_base/`."""

    def __init__(self, runbooks_dir: Path | None = None) -> None:
        self._runbooks: dict[str, RunbookInfo] = {}
        if runbooks_dir is not None and runbooks_dir.exists():
            self._load_directory(runbooks_dir)

    def _load_directory(self, runbooks_dir: Path) -> None:
        for file_path in sorted(runbooks_dir.glob("SOP-*.md")):
            info = self._parse_markdown(file_path)
            self._runbooks[info.runbook_id] = info

    @staticmethod
    def _extract_meta(content: str, key: str) -> str | None:
        match = re.search(rf"{re.escape(key)}[^:\n]*:\**\s*`([^`]+)`", content)
        return match.group(1).strip() if match else None

    def _parse_markdown(self, file_path: Path) -> RunbookInfo:
        content = file_path.read_text(encoding="utf-8")
        lines = [line.strip() for line in content.splitlines()]
        title = next((line[2:].strip() for line in lines if line.startswith("# ")), file_path.stem)

        fallback_id = file_path.stem.split("_", 1)[0]
        runbook_id = self._extract_meta(content, "runbook_id") or fallback_id
        error_category = self._extract_meta(content, "error_category")
        root_cause_service = self._extract_meta(content, "root_cause_service")

        steps: list[str] = []
        for line in lines:
            if re.match(r"^\d+\.\s+\*\*Bước\s+", line):
                cleaned = line.replace("**", "")
                steps.append(cleaned)

        return RunbookInfo(
            runbook_id=runbook_id,
            title=title,
            file_name=file_path.name,
            error_category=error_category,
            root_cause_service=root_cause_service,
            summary_steps=tuple(steps),
            content=content,
        )

    def get(self, runbook_id: str) -> RunbookInfo | None:
        """Lấy thông tin quy trình theo mã `SOP-NNN`."""
        return self._runbooks.get(runbook_id.strip().upper())

    def list_all(self) -> list[RunbookInfo]:
        """Liệt kê toàn bộ quy trình SOP đã nạp theo thứ tự mã."""
        return [self._runbooks[key] for key in sorted(self._runbooks.keys())]

    def match(
        self,
        *,
        error_category: str | None,
        root_cause_service: str | None,
    ) -> RunbookInfo | None:
        """Tìm quy trình SOP phù hợp nhất theo cặp (nhóm lỗi, dịch vụ gốc)."""
        if error_category == ErrorCategory.UNKNOWN.value:
            return None
        items = self.list_all()
        if error_category and root_cause_service:
            for item in items:
                if (
                    item.error_category == error_category
                    and item.root_cause_service == root_cause_service
                ):
                    return item
        if error_category:
            for item in items:
                if item.error_category == error_category:
                    return item
        if root_cause_service:
            for item in items:
                if item.root_cause_service == root_cause_service:
                    return item
        return None


@dataclass(frozen=True)
class CandidateScore:
    """Chi tiết điểm đánh giá đa tín hiệu cho từng dịch vụ nghi ngờ gây lỗi gốc."""

    service: str
    total_score: float
    topology_score: float
    temporal_score: float
    anomaly_score: float
    anomalous_descendants: int
    explained_callers: int


@dataclass(frozen=True)
class RootCauseAnalysis:
    """Kết quả khoanh vùng lỗi gốc, nguyên nhân nghi ngờ và quy trình khuyến nghị."""

    root_cause_service: str | None
    root_cause_candidates: list[CandidateScore]
    impacted_services: list[str]
    blast_radius: list[str]
    error_category: str
    severity: str
    title: str
    suspected_cause: str
    runbook_id: str | None
    runbook: RunbookInfo | None
    confidence: float


_CATEGORY_CAUSE_TEMPLATES: dict[ErrorCategory, tuple[str, str]] = {
    ErrorCategory.DB_POOL_EXHAUSTION: (
        "Cạn kiệt vùng kết nối cơ sở dữ liệu tại {svc}",
        "Cạn kiệt Connection Pool hoặc tranh chấp khóa bảng kéo dài tại {svc}, "
        "làm nghẽn các dịch vụ truy vấn và tầng cổng biên.",
    ),
    ErrorCategory.AUTH_FAILURE: (
        "Lỗi xác thực / chứng thư số tại {svc}",
        "Kho chứng thư số hoặc khóa xác thực gặp sự cố tại {svc}, "
        "gây từ chối xác thực và lỗi cổng biên HTTP 502.",
    ),
    ErrorCategory.RESOURCE_SATURATION: (
        "Cạn kiệt tài nguyên bộ nhớ tại {svc}",
        "Bộ nhớ đệm tại {svc} chạm ngưỡng giới hạn gây loại bỏ khóa hàng loạt "
        "và làm suy giảm tốc độ phản hồi toàn tuyến.",
    ),
    ErrorCategory.UPSTREAM_TIMEOUT: (
        "Nghẽn luồng xử lý và quá tải tại {svc}",
        "Nhóm luồng xử lý tại {svc} bị quá tải hoặc treo phản hồi, "
        "dẫn tới hết thời gian chờ HTTP 504 ở tầng điều phối.",
    ),
    ErrorCategory.NETWORK_ERROR: (
        "Gián đoạn kết nối mạng tới {svc}",
        "Phát sinh lỗi kết nối mạng (từ chối hoặc ngắt kết nối) liên quan tới {svc}.",
    ),
    ErrorCategory.UNKNOWN: (
        "Bất thường đa dịch vụ tập trung quanh {svc}",
        "Ghi nhận chuỗi sự kiện bất thường có tâm điểm nghi ngờ tại {svc}; "
        "cần rà soát nhật ký chi tiết.",
    ),
}


class MultiSignalRootCauseLocalizer:
    """Khoanh vùng dịch vụ gây lỗi gốc dựa trên Đồ thị + Thứ tự thời gian + Điểm ML."""

    def __init__(
        self,
        graph: ServiceDependencyGraph,
        runbook_catalog: RunbookCatalog | None = None,
    ) -> None:
        self.graph = graph
        self.runbook_catalog = runbook_catalog or RunbookCatalog()

    def analyze(
        self,
        cluster: CorrelatedCluster,
        classification: ErrorClassification,
    ) -> RootCauseAnalysis:
        """Phân tích một cụm sự kiện tương quan để xác định dịch vụ lỗi gốc và SOP."""
        registered = set(self.graph.services)
        known = [svc for svc in cluster.anomalous_services if svc in registered]
        candidates_pool = known if known else list(cluster.anomalous_services)
        known_set = set(known)

        first_times = {
            svc: _as_utc(cluster.service_first_seen.get(svc, cluster.window_start))
            for svc in candidates_pool
        }
        if first_times:
            t_min = min(first_times.values())
            t_max = max(first_times.values())
            span = (t_max - t_min).total_seconds()
        else:
            t_min = _as_utc(cluster.window_start)
            span = 0.0

        scored: list[CandidateScore] = []
        total_known = max(1, len(known_set) - 1)
        total_registered = max(1, len(registered) - 1)

        for svc in candidates_pool:
            if svc in registered:
                anomalous_desc = len(self.graph.get_descendants(svc) & known_set)
                all_ancestors = self.graph.get_ancestors(svc)
                explained_callers = len(all_ancestors & known_set)
                explain_ratio = explained_callers / total_known if len(known_set) > 1 else 1.0
                depth_factor = min(1.0, len(all_ancestors) / total_registered)
                topology_score = round(
                    0.65 * (1.0 / (1.0 + anomalous_desc))
                    + 0.25 * explain_ratio
                    + 0.10 * depth_factor,
                    4,
                )
            else:
                anomalous_desc = 0
                explained_callers = 0
                topology_score = 0.1

            if span > 0.0:
                pos = (first_times[svc] - t_min).total_seconds() / span
                temporal_score = round(1.0 - 0.8 * pos, 4)
            else:
                temporal_score = 1.0

            anomaly_score = round(float(cluster.service_peak_scores.get(svc, 0.0)), 4)
            total_score = round(
                0.55 * topology_score + 0.25 * temporal_score + 0.20 * anomaly_score,
                4,
            )
            scored.append(
                CandidateScore(
                    service=svc,
                    total_score=total_score,
                    topology_score=topology_score,
                    temporal_score=temporal_score,
                    anomaly_score=anomaly_score,
                    anomalous_descendants=anomalous_desc,
                    explained_callers=explained_callers,
                )
            )

        scored.sort(
            key=lambda item: (
                -item.total_score,
                item.anomalous_descendants,
                -item.explained_callers,
                item.service,
            )
        )

        root_cause = scored[0].service if scored else None
        blast_radius = (
            self.graph.get_blast_radius(root_cause)
            if root_cause and root_cause in registered
            else []
        )
        impacted = [svc for svc in blast_radius if svc in known_set]

        if cluster.max_anomaly_score >= 0.85 or (
            root_cause in {"core-database", "redis-cache"} and len(impacted) >= 2
        ):
            severity = "CRITICAL"
        elif cluster.max_anomaly_score >= 0.70 or len(impacted) >= 1:
            severity = "HIGH"
        elif cluster.max_anomaly_score >= 0.55:
            severity = "MEDIUM"
        else:
            severity = "LOW"

        category = classification.error_category
        title_tpl, cause_tpl = _CATEGORY_CAUSE_TEMPLATES.get(
            category,
            _CATEGORY_CAUSE_TEMPLATES[ErrorCategory.UNKNOWN],
        )
        svc_label = root_cause or "hệ thống"
        title = title_tpl.format(svc=svc_label)
        suspected_cause = cause_tpl.format(svc=svc_label)

        runbook = self.runbook_catalog.match(
            error_category=category.value,
            root_cause_service=root_cause,
        )

        top_score = scored[0].total_score if scored else 0.0
        confidence = round(min(0.99, 0.5 * top_score + 0.5 * classification.confidence), 4)

        return RootCauseAnalysis(
            root_cause_service=root_cause,
            root_cause_candidates=scored,
            impacted_services=impacted,
            blast_radius=blast_radius,
            error_category=category.value,
            severity=severity,
            title=title,
            suspected_cause=suspected_cause,
            runbook_id=runbook.runbook_id if runbook is not None else None,
            runbook=runbook,
            confidence=confidence,
        )
