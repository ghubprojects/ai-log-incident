"""Chuẩn hóa ngữ cảnh sự cố và dựng prompt an toàn (đã che mờ PII) cho Local LLM."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.ingestion.sanitizer import default_sanitizer

if TYPE_CHECKING:
    from app.llm_advisor.retriever import RetrievedChunk


@dataclass(frozen=True)
class IncidentContext:
    """Hồ sơ sự cố đã được lõi ML/RCA gom gọn làm ngữ cảnh tư vấn."""

    incident_id: str
    title: str
    severity: str
    error_category: str | None = None
    root_cause_service: str | None = None
    impacted_services: tuple[str, ...] = ()
    blast_radius: tuple[str, ...] = ()
    suspected_cause: str | None = None
    runbook_id: str | None = None
    anomaly_score: float | None = None
    window_start: str | None = None
    window_end: str | None = None
    representative_logs: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdvisorPrompt:
    """Cặp system/user prompt hoàn chỉnh kèm danh sách trích dẫn nguồn tri thức."""

    system_prompt: str
    user_prompt: str
    citations: tuple[str, ...]
    estimated_tokens: int
    truncated: bool


_DEFAULT_SYSTEM_PROMPT = (
    "Bạn là Trợ lý Kỹ thuật vận hành hệ thống nội bộ tại C06. "
    "Hãy phân tích hồ sơ sự cố đã được lõi ML/RCA khoanh vùng và CHỈ dựa trên "
    "dữ liệu sự cố cùng các đoạn trích SOP/hướng dẫn được cung cấp.\n"
    "Yêu cầu bắt buộc:\n"
    "1. Trình bày bằng tiếng Việt chuẩn mực, súc tích, chia đúng 3 mục:\n"
    "   (1) Tóm tắt sự cố: viết ngắn gọn 1–2 câu nêu bản chất sự cố và tác động chính "
    "(KHÔNG chép lại danh sách trường metadata như Mã sự cố, Cửa sổ thời gian, Nhóm lỗi).\n"
    "   (2) Phân tích nguyên nhân gốc & lan truyền: nêu gọn nguyên nhân tại dịch vụ gốc "
    "và chuỗi ảnh hưởng.\n"
    "   (3) Các bước kiểm tra và khắc phục ưu tiên: liệt kê đủ 3–4 bước hành động cụ thể; "
    "đặt lệnh ngắn bằng backtick hoặc khối lệnh ngay dưới bước tương ứng.\n"
    "2. Mọi khuyến nghị kỹ thuật từ tài liệu phải gắn mã trích dẫn đúng định dạng "
    "[<chunk_id>] (ví dụ [SOP-001#sec-3]). Không bịa đặt lệnh hoặc tham số ngoài tài liệu.\n"
    "3. Không lặp lại hoặc suy đoán thông tin định danh cá nhân hay khóa bí mật đã che mờ."
)


class PromptBuilder:
    """Dựng prompt có kiểm soát kích thước và bảo vệ PII hai lớp cho LLM nội bộ."""

    def __init__(
        self,
        *,
        max_context_chars: int = 3000,
        max_log_samples: int = 6,
        max_log_line_chars: int = 280,
    ) -> None:
        self._max_context_chars = max(256, max_context_chars)
        self._max_log_samples = max(1, max_log_samples)
        self._max_log_line_chars = max(60, max_log_line_chars)

    def _sanitize_line(self, raw_text: str, *, max_chars: int | None = None) -> str:
        cleaned = " ".join(default_sanitizer.sanitize(raw_text).sanitized_message.split())
        if max_chars is not None and len(cleaned) > max_chars:
            return f"{cleaned[: max_chars - 3]}..."
        return cleaned

    def build(
        self,
        incident: IncidentContext,
        retrieved_chunks: Sequence[RetrievedChunk],
    ) -> AdvisorPrompt:
        """Tạo `AdvisorPrompt` từ hồ sơ sự cố đã gom gọn và kết quả truy hồi RAG."""
        safe_title = self._sanitize_line(incident.title)
        safe_cause = (
            self._sanitize_line(incident.suspected_cause)
            if incident.suspected_cause
            else "Chưa xác định rõ từ tín hiệu hiện tại"
        )

        seen_logs: list[str] = []
        for raw_line in incident.representative_logs:
            cleaned = self._sanitize_line(raw_line, max_chars=self._max_log_line_chars)
            if cleaned and cleaned not in seen_logs:
                seen_logs.append(cleaned)
            if len(seen_logs) >= self._max_log_samples:
                break

        impacted_str = ", ".join(incident.impacted_services) or "Không ghi nhận"
        blast_str = ", ".join(incident.blast_radius) or "Không ghi nhận"
        score_str = (
            f"{incident.anomaly_score:.4f}" if incident.anomaly_score is not None else "N/A"
        )
        window_str = (
            f"{incident.window_start or '?'} -> {incident.window_end or '?'}"
            if (incident.window_start or incident.window_end)
            else "N/A"
        )

        header_lines = [
            "=== HỒ SƠ SỰ CỐ ĐÃ KHOANH VÙNG ===",
            f"- Mã sự cố: {incident.incident_id}",
            f"- Tiêu đề: {safe_title}",
            f"- Mức độ: {incident.severity} | Điểm bất thường: {score_str}",
            f"- Nhóm lỗi kỹ thuật: {incident.error_category or 'UNKNOWN'}",
            f"- Dịch vụ nghi ngờ gây lỗi gốc: {incident.root_cause_service or 'Chưa xác định'}",
            f"- Dịch vụ ảnh hưởng trực tiếp: {impacted_str}",
            f"- Phạm vi lan truyền (Blast Radius): {blast_str}",
            f"- Quy trình đối sánh (RCA): {incident.runbook_id or 'Chưa khớp'}",
            f"- Cửa sổ thời gian: {window_str}",
            f"- Nhận định sơ bộ: {safe_cause}",
            "",
            "=== MẪU NHẬT KÝ ĐẠI DIỆN ĐÃ LÀM SẠCH ===",
        ]
        if seen_logs:
            header_lines.extend(f"- {line}" for line in seen_logs)
        else:
            header_lines.append("- Không có dòng nhật ký mẫu đính kèm.")

        base_prompt = "\n".join(header_lines)
        kb_header = "\n\n=== TÀI LIỆU KỸ THUẬT & QUY TRÌNH SOP LIÊN QUAN ===\n"
        truncated = False

        if len(base_prompt) >= self._max_context_chars:
            truncated = len(base_prompt) > self._max_context_chars or bool(retrieved_chunks)
            user_prompt = base_prompt[: self._max_context_chars]
            estimated_tokens = max(1, (len(_DEFAULT_SYSTEM_PROMPT) + len(user_prompt)) // 3)
            return AdvisorPrompt(
                system_prompt=_DEFAULT_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                citations=(),
                estimated_tokens=estimated_tokens,
                truncated=truncated,
            )

        selected_blocks: list[str] = []
        citations: list[str] = []
        used_chars = len(base_prompt)

        for idx, item in enumerate(retrieved_chunks):
            chunk = item.chunk
            block = (
                f"[{chunk.chunk_id}] {chunk.title} — {chunk.section_heading}\n"
                f"{chunk.content.strip()}"
            )
            prefix_len = len(kb_header) if idx == 0 else 2  # "\n\n" giữa các đoạn trích
            projected_len = used_chars + prefix_len + len(block)

            if projected_len <= self._max_context_chars:
                selected_blocks.append(block)
                citations.append(chunk.chunk_id)
                used_chars = projected_len
                continue

            truncated = True
            remaining = self._max_context_chars - used_chars - prefix_len
            if not selected_blocks and remaining >= 120:
                clipped = f"{block[: remaining - 3].rstrip()}..."
                selected_blocks.append(clipped)
                citations.append(chunk.chunk_id)
                used_chars += prefix_len + len(clipped)
            break

        if selected_blocks:
            user_prompt = base_prompt + kb_header + "\n\n".join(selected_blocks)
        else:
            user_prompt = base_prompt
            if retrieved_chunks:
                truncated = True

        estimated_tokens = max(1, (len(_DEFAULT_SYSTEM_PROMPT) + len(user_prompt)) // 3)
        return AdvisorPrompt(
            system_prompt=_DEFAULT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            citations=tuple(citations),
            estimated_tokens=estimated_tokens,
            truncated=truncated,
        )
