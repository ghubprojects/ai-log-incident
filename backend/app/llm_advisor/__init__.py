"""Phân hệ mở rộng (Giai đoạn 3 - Tháng 5 - Tháng 6):
Tích hợp Local LLM chạy nội bộ kết hợp tài liệu SOP/Runbook trong `knowledge_base/`
để giải thích tóm tắt sự cố đã khoanh vùng và đề xuất hướng xử lý.
"""

from app.llm_advisor.prompts import AdvisorPrompt, IncidentContext, PromptBuilder
from app.llm_advisor.retriever import (
    KnowledgeChunk,
    KnowledgeRetriever,
    MarkdownChunker,
    RetrievedChunk,
)

__all__ = [
    "AdvisorPrompt",
    "IncidentContext",
    "KnowledgeChunk",
    "KnowledgeRetriever",
    "MarkdownChunker",
    "PromptBuilder",
    "RetrievedChunk",
]
