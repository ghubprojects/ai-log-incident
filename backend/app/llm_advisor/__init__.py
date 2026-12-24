"""Phân hệ mở rộng (Giai đoạn 3 - Tháng 5 - Tháng 6):
Tích hợp Local LLM chạy nội bộ kết hợp tài liệu SOP/Runbook trong `knowledge_base/`
để giải thích tóm tắt sự cố đã khoanh vùng và đề xuất hướng xử lý.
"""

from app.llm_advisor.engine import (
    AdvisorCitation,
    AdvisorConfig,
    AdvisorStatus,
    IncidentAdviceResult,
    LlamaCppBackend,
    LocalAdvisorEngine,
    LocalLLMBackend,
    is_llama_cpp_available,
)
from app.llm_advisor.prompts import AdvisorPrompt, IncidentContext, PromptBuilder
from app.llm_advisor.retriever import (
    KnowledgeChunk,
    KnowledgeRetriever,
    MarkdownChunker,
    RetrievedChunk,
)

__all__ = [
    "AdvisorCitation",
    "AdvisorConfig",
    "AdvisorPrompt",
    "AdvisorStatus",
    "IncidentAdviceResult",
    "IncidentContext",
    "KnowledgeChunk",
    "KnowledgeRetriever",
    "LlamaCppBackend",
    "LocalAdvisorEngine",
    "LocalLLMBackend",
    "MarkdownChunker",
    "PromptBuilder",
    "RetrievedChunk",
    "is_llama_cpp_available",
]
