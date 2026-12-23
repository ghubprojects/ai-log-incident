"""Phân hệ 1: Chuẩn hóa dấu thời gian, mức độ nhật ký, trace_id và thuộc tính cấu trúc."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))

_LEVEL_ALIASES: dict[str, str] = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARN": "WARN",
    "WARNING": "WARN",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "CRITICAL": "CRITICAL",
    "FATAL": "CRITICAL",
}

_KV_PATTERN = re.compile(r"\b([A-Za-z][A-Za-z0-9_.-]*)=([^\s,;)\]}]+)")
_HTTP_STATUS_PATTERN = re.compile(r"\bHTTP\s+(\d{3})\b")
_INT_PATTERN = re.compile(r"^-?(?:0|[1-9]\d*)$")
_FLOAT_PATTERN = re.compile(r"^-?\d+\.\d+$")


def _coerce_scalar(raw_value: str) -> str | int | float | bool:
    """Chuyển đổi kiểu dữ liệu an toàn cho giá trị thuộc tính đã làm sạch."""
    value = raw_value.strip("'\"")
    if "<MASKED_" in value:
        return value
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_PATTERN.match(value):
        return int(value)
    if _FLOAT_PATTERN.match(value):
        return float(value)
    return value


@dataclass(frozen=True)
class NormalizedLog:
    """Bản ghi nhật ký đã được chuẩn hóa cấu trúc và múi giờ sau khi che mờ PII."""

    timestamp: datetime
    service: str
    level: str
    trace_id: str | None
    sanitized_message: str
    masked_count: int
    attributes: dict[str, str | int | float | bool]


class LogNormalizer:
    """Bộ chuẩn hóa siêu dữ liệu và trích xuất thuộc tính từ thông điệp nhật ký đã làm sạch."""

    def parse_timestamp(self, value: str | datetime | None) -> datetime:
        """Chuẩn hóa dấu thời gian đầu vào về múi giờ Việt Nam (UTC+7)."""
        if value is None:
            return datetime.now(VN_TZ)
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=VN_TZ)
            return value.astimezone(VN_TZ)

        text = value.strip()
        if not text:
            return datetime.now(VN_TZ)
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return datetime.now(VN_TZ)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=VN_TZ)
        return parsed.astimezone(VN_TZ)

    def normalize_level(self, level: str | None) -> str:
        """Chuẩn hóa mức độ nhật ký về tập chuẩn: DEBUG, INFO, WARN, ERROR, CRITICAL."""
        if not level:
            return "INFO"
        return _LEVEL_ALIASES.get(level.strip().upper(), "INFO")

    def extract_attributes(self, sanitized_message: str) -> dict[str, str | int | float | bool]:
        """Trích xuất cặp key=value và mã trạng thái HTTP từ thông điệp đã che mờ PII."""
        attributes: dict[str, str | int | float | bool] = {}
        for match in _KV_PATTERN.finditer(sanitized_message):
            key = match.group(1)
            raw_val = match.group(2)
            attributes[key] = _coerce_scalar(raw_val)

        http_match = _HTTP_STATUS_PATTERN.search(sanitized_message)
        if http_match and "http_status" not in attributes:
            attributes["http_status"] = int(http_match.group(1))

        return attributes

    def normalize(
        self,
        *,
        service: str,
        sanitized_message: str,
        masked_count: int = 0,
        level: str = "INFO",
        timestamp: str | datetime | None = None,
        trace_id: str | None = None,
    ) -> NormalizedLog:
        """Chuẩn hóa toàn bộ trường dữ liệu của một bản ghi nhật ký đã qua bộ lọc PII."""
        normalized_service = service.strip() or "unknown-service"
        attributes = self.extract_attributes(sanitized_message)

        explicit_trace = trace_id.strip() if trace_id else ""
        if explicit_trace:
            resolved_trace_id: str | None = explicit_trace
        elif "trace_id" in attributes:
            resolved_trace_id = str(attributes["trace_id"])
        else:
            resolved_trace_id = None

        return NormalizedLog(
            timestamp=self.parse_timestamp(timestamp),
            service=normalized_service,
            level=self.normalize_level(level),
            trace_id=resolved_trace_id,
            sanitized_message=sanitized_message,
            masked_count=masked_count,
            attributes=attributes,
        )


default_normalizer = LogNormalizer()
