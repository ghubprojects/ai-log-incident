"""Phân hệ 1: Đường ống xử lý nhật ký khép kín (Sanitize -> Normalize -> Drain3 Mine)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.ingestion.normalizer import LogNormalizer, default_normalizer
from app.ingestion.sanitizer import LogSanitizer, default_sanitizer
from app.ingestion.template_miner import LogTemplate, LogTemplateMiner


@dataclass(frozen=True)
class ProcessedLogRecord:
    """Bản ghi nhật ký hoàn chỉnh sau khi đi qua toàn bộ đường ống xử lý sơ cấp."""

    timestamp: datetime
    service: str
    level: str
    trace_id: str | None
    sanitized_message: str
    masked_count: int
    template_id: str
    template_pattern: str
    template_occurrence_count: int
    template_change_type: str
    attributes: dict[str, str | int | float | bool]


class LogIngestionPipeline:
    """Điều phối xử lý nhật ký theo đúng thứ tự an toàn: Ẩn PII -> Chuẩn hóa -> Drain3."""

    def __init__(
        self,
        sanitizer: LogSanitizer | None = None,
        normalizer: LogNormalizer | None = None,
        template_miner: LogTemplateMiner | None = None,
    ) -> None:
        self.sanitizer = sanitizer or default_sanitizer
        self.normalizer = normalizer or default_normalizer
        self.template_miner = template_miner or LogTemplateMiner()

    def process(
        self,
        *,
        service: str,
        raw_message: str,
        level: str = "INFO",
        timestamp: str | datetime | None = None,
        trace_id: str | None = None,
    ) -> ProcessedLogRecord:
        """Xử lý một bản ghi nhật ký thô qua 3 bước: che mờ PII, chuẩn hóa và trích xuất mẫu."""
        sanitized = self.sanitizer.sanitize(raw_message)
        normalized = self.normalizer.normalize(
            service=service,
            sanitized_message=sanitized.sanitized_message,
            masked_count=sanitized.masked_count,
            level=level,
            timestamp=timestamp,
            trace_id=trace_id,
        )
        template = self.template_miner.mine(normalized.sanitized_message)

        return ProcessedLogRecord(
            timestamp=normalized.timestamp,
            service=normalized.service,
            level=normalized.level,
            trace_id=normalized.trace_id,
            sanitized_message=normalized.sanitized_message,
            masked_count=normalized.masked_count,
            template_id=template.template_id,
            template_pattern=template.template_pattern,
            template_occurrence_count=template.occurrence_count,
            template_change_type=template.change_type,
            attributes=normalized.attributes,
        )

    def process_batch(self, records: Iterable[Mapping[str, Any]]) -> list[ProcessedLogRecord]:
        """Xử lý tuần tự một lô bản ghi nhật ký (tương thích định dạng từ bộ giả lập)."""
        processed: list[ProcessedLogRecord] = []
        for entry in records:
            raw_msg = str(entry.get("raw_message") or entry.get("message") or "")
            raw_ts = entry.get("timestamp")
            ts_arg: str | datetime | None = (
                raw_ts if isinstance(raw_ts, str | datetime) else None
            )
            raw_trace = entry.get("trace_id")
            trace_arg = str(raw_trace) if raw_trace is not None else None

            processed.append(
                self.process(
                    service=str(entry.get("service", "unknown-service")),
                    raw_message=raw_msg,
                    level=str(entry.get("level", "INFO")),
                    timestamp=ts_arg,
                    trace_id=trace_arg,
                )
            )
        return processed

    def list_templates(self) -> list[LogTemplate]:
        """Trả về danh mục mẫu nhật ký hiện tại đã trích xuất từ Drain3."""
        return self.template_miner.list_templates()
