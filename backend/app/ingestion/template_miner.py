"""Phân hệ 1: Trích xuất mẫu nhật ký chuẩn hóa (LogTemplate) bằng thuật toán Drain3."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from drain3 import TemplateMiner
from drain3.file_persistence import FilePersistence
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig


@dataclass(frozen=True)
class LogTemplate:
    """Mẫu nhật ký bất biến được bóc tách từ cụm Drain3."""

    template_id: str
    cluster_id: int
    template_pattern: str
    occurrence_count: int
    change_type: str


def _build_drain_config(
    sim_th: float,
    depth: int,
    max_children: int,
    max_clusters: int,
) -> TemplateMinerConfig:
    """Khởi tạo cấu hình Drain3 với tập luật ẩn tham số động giữ nguyên ngữ nghĩa lỗi."""
    cfg = TemplateMinerConfig()
    cfg.drain_sim_th = sim_th
    cfg.drain_depth = depth
    cfg.drain_max_children = max_children
    cfg.drain_max_clusters = max_clusters
    cfg.drain_extra_delimiters = [",", "(", ")"]
    cfg.parametrize_numeric_tokens = True
    cfg.snapshot_compress_state = True
    cfg.masking_instructions = [
        MaskingInstruction(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
            "UUID",
        ),
        MaskingInstruction(r"\btr-\d+\b", "TRACE_ID"),
        MaskingInstruction(r"\b(?:UNIT|BATCH)_[A-Za-z0-9_-]+\b", "ENTITY_ID"),
        MaskingInstruction(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b", "IP"),
        MaskingInstruction(r"\b\d+(?:\.\d+)?(?:ms|us|s)\b", "DURATION"),
        MaskingInstruction(r"(?<==)\d+/\d+\b", "RATIO"),
        MaskingInstruction(r"(?<!status=)(?<==)\d+(?:\.\d+)?\b", "NUM"),
        MaskingInstruction(r"(?<!HTTP )(?<=\s)\d+(?:\.\d+)?(?=\s|$)", "NUM"),
    ]
    return cfg


class LogTemplateMiner:
    """Bộ bóc tách mẫu nhật ký an toàn đa luồng dựa trên Drain3 và lưu trạng thái cục bộ."""

    def __init__(
        self,
        state_file: Path | None = None,
        *,
        sim_th: float = 0.5,
        depth: int = 4,
        max_children: int = 100,
        max_clusters: int = 1024,
    ) -> None:
        self._lock = threading.Lock()
        self._state_file = state_file
        self._last_snapshot_monotonic: float | None = None
        if state_file is not None:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            persistence = FilePersistence(str(state_file))
        else:
            persistence = None

        config = _build_drain_config(
            sim_th=sim_th,
            depth=depth,
            max_children=max_children,
            max_clusters=max_clusters,
        )
        self._miner = TemplateMiner(persistence_handler=persistence, config=config)

    def mine(self, sanitized_message: str) -> LogTemplate:
        """Đưa thông điệp nhật ký đã che mờ PII vào Drain3 để phân cụm và trích xuất mẫu."""
        with self._lock:
            res = self._miner.add_log_message(sanitized_message)
            cluster_id = int(res["cluster_id"])
            return LogTemplate(
                template_id=f"T{cluster_id:04d}",
                cluster_id=cluster_id,
                template_pattern=str(res["template_mined"]),
                occurrence_count=int(res["cluster_size"]),
                change_type=str(res["change_type"]),
            )

    def list_templates(self) -> list[LogTemplate]:
        """Liệt kê toàn bộ mẫu nhật ký đã học theo thứ tự tần suất xuất hiện giảm dần."""
        with self._lock:
            clusters = sorted(
                self._miner.drain.clusters,
                key=lambda cluster: (-cluster.size, cluster.cluster_id),
            )
            return [
                LogTemplate(
                    template_id=f"T{cluster.cluster_id:04d}",
                    cluster_id=int(cluster.cluster_id),
                    template_pattern=str(cluster.get_template()),
                    occurrence_count=int(cluster.size),
                    change_type="loaded",
                )
                for cluster in clusters
            ]

    @property
    def template_count(self) -> int:
        """Tổng số cụm mẫu nhật ký hiện có trong cây Drain3."""
        with self._lock:
            return len(self._miner.drain.clusters)

    def save_snapshot(
        self,
        reason: str = "manual",
        *,
        min_interval_seconds: float = 0.0,
    ) -> bool:
        """Lưu trạng thái cây mẫu Drain3 ra tệp cục bộ nếu đã cấu hình persistence."""
        with self._lock:
            if self._miner.persistence_handler is None:
                return False
            now = time.monotonic()
            if (
                min_interval_seconds > 0
                and self._last_snapshot_monotonic is not None
                and (now - self._last_snapshot_monotonic) < min_interval_seconds
            ):
                return False
            self._miner.save_state(reason)
            self._last_snapshot_monotonic = now
            return True
