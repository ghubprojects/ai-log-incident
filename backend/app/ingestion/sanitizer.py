"""Phân hệ 1: Thu thập, che mờ thông tin nhạy cảm (PII/Secret) và trích xuất mẫu nhật ký."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SanitizeResult:
    """Kết quả làm sạch thông tin nhạy cảm trên một bản ghi nhật ký."""

    sanitized_message: str
    masked_count: int


class LogSanitizer:
    """Bộ lọc che mờ số định danh cá nhân (12 chữ số), JWT/Bearer token và khóa bí mật."""

    _SECRET_KEYS = (
        r"(?:access[_-]?token|refresh[_-]?token|id[_-]?token|token|"
        r"password|passwd|pwd|client[_-]?secret|secret|api[_-]?key|private[_-]?key)"
    )

    _RULES: list[tuple[re.Pattern[str], str]] = [
        # 1. Bearer JWT (định dạng 3 phần header.payload.signature)
        (
            re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+"),
            r"\1<MASKED_JWT>",
        ),
        # 2. Opaque Bearer Token (OAuth2 / API Bearer token không có cấu trúc 3 phần)
        (
            re.compile(r"(?i)\b(bearer\s+)(?!<MASKED_)[A-Za-z0-9\-._~+/]+=*"),
            r"\1<MASKED_TOKEN>",
        ),
        # 3. Chuỗi JWT đứng độc lập không kèm từ khóa Bearer (bắt đầu bằng eyJ...)
        (
            re.compile(r"\beyJ[A-Za-z0-9\-_]{4,}\.eyJ[A-Za-z0-9\-_]{4,}\.[A-Za-z0-9\-_]{4,}"),
            "<MASKED_JWT>",
        ),
        # 3b. Header Authorization: Basic <base64>
        (
            re.compile(
                r"(?i)(\b(?:proxy-)?authorization\s*[:=]\s*basic\s+)(?!<MASKED_)[A-Za-z0-9+/=_-]{4,}"
            ),
            r"\1<MASKED_BASIC_AUTH>",
        ),
        # 3c. Mật khẩu trong chuỗi kết nối URI (postgres://user:pass@host, redis://:pass@host)
        (
            re.compile(r"(://[^:/\s@]*:)(?!<MASKED_)[^@\s/]+(@)"),
            r"\1<MASKED_SECRET>\2",
        ),
        # 4a. Khóa bí mật/mật khẩu có bọc dấu nháy (hỗ trợ cả JSON lẫn key="value")
        (
            re.compile(
                rf"""(?i)(['"]?\b{_SECRET_KEYS}\b['"]?\s*[:=]\s*)(['"])(?!<MASKED_)(?:\\.|(?!\2).)*\2"""
            ),
            r"\1\2<MASKED_SECRET>\2",
        ),
        # 4b. Khóa bí mật/mật khẩu dạng key=value không bọc nháy (giữ nguyên dấu đóng ngoặc ), }, ])
        (
            re.compile(
                rf"""(?i)(\b{_SECRET_KEYS}\b\s*[:=]\s*)(?!['"]|<MASKED_)[^\s,'";)\]}}>]+"""
            ),
            r"\1<MASKED_SECRET>",
        ),
        # 5. Mã số định danh cá nhân / CCCD 12 chữ số (loại trừ nhánh 12 ký tự cuối của mã UUID)
        (
            re.compile(
                r"(?<![0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-)"
                r"(?<![0-9A-Za-z])\d{12}(?![0-9A-Za-z])"
            ),
            "<MASKED_ID_12>",
        ),
    ]

    def sanitize(self, raw_message: str) -> SanitizeResult:
        """Quét và thay thế toàn bộ thông tin nhạy cảm trong nội dung nhật ký thô."""
        text = raw_message
        total_masked = 0
        for pattern, replacement in self._RULES:
            text, count = pattern.subn(replacement, text)
            total_masked += count
        return SanitizeResult(sanitized_message=text, masked_count=total_masked)


default_sanitizer = LogSanitizer()
