"""Kiểm thử đơn vị cho bộ truy hồi tri thức RAG nội bộ và PromptBuilder an toàn PII."""

from __future__ import annotations

import pytest

from app.llm_advisor import (
    IncidentContext,
    KnowledgeRetriever,
    MarkdownChunker,
    PromptBuilder,
)
from tests.conftest import PROJECT_ROOT

KNOWLEDGE_BASE_DIR = PROJECT_ROOT / "knowledge_base"


def test_markdown_chunker_loads_all_runbooks_and_guides() -> None:
    chunker = MarkdownChunker()
    chunks = chunker.load_directory(KNOWLEDGE_BASE_DIR)
    doc_ids = {chunk.doc_id for chunk in chunks}

    assert {
        "SOP-001",
        "SOP-002",
        "SOP-003",
        "SOP-004",
        "SOP-005",
        "GUIDE-001",
        "GUIDE-002",
    }.issubset(doc_ids)

    runbook_chunks = [c for c in chunks if c.doc_type == "runbook"]
    guide_chunks = [c for c in chunks if c.doc_type == "guide"]
    assert len(runbook_chunks) >= 15
    assert len(guide_chunks) >= 5
    for chunk in chunks:
        assert "#" in chunk.chunk_id
        assert chunk.title
        assert chunk.section_heading
        assert chunk.content


@pytest.mark.parametrize(
    ("symptom_query", "expected_sop"),
    [
        (
            "FATAL: remaining connection slots are reserved PoolTimeoutException "
            "active_conn=100/100 wait_lock_ms=7200",
            "SOP-001",
        ),
        (
            "SignatureVerificationError certificate keystore expired verify_failed HTTP 502",
            "SOP-002",
        ),
        (
            "OOM command not allowed when used memory maxmemory evicted_keys RedisTimeoutError",
            "SOP-003",
        ),
        (
            "WorkerPoolStarvedError exceeded deadline 4500ms cpu_pct=98 HTTP 504 Gateway Timeout",
            "SOP-004",
        ),
        (
            "ConnectionRefusedError connection refused broken pipe dns lookup failed "
            "network unreachable socket timeout",
            "SOP-005",
        ),
    ],
)
def test_retriever_hits_expected_sop_across_all_five_error_categories_without_runbook_hint(
    symptom_query: str,
    expected_sop: str,
) -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    results = retriever.retrieve(symptom_query, top_k=3)
    assert len(results) >= 1
    assert results[0].chunk.doc_id == expected_sop
    assert results[0].score > 0.1


def test_retriever_for_incident_boosts_metadata_and_retrieves_remediation_steps() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    incident = IncidentContext(
        incident_id="INC-20261224-001",
        title="Cạn kiệt vùng kết nối core-database",
        severity="CRITICAL",
        error_category="DB_POOL_EXHAUSTION",
        root_cause_service="core-database",
        impacted_services=("query-service", "sync-worker", "api-gateway"),
        blast_radius=("api-gateway", "query-service", "sync-worker"),
        suspected_cause="Giao dịch giữ khóa lâu làm đầy connection pool PostgreSQL",
        runbook_id="SOP-001",
        anomaly_score=0.95,
        representative_logs=(
            "FATAL: remaining connection slots are reserved (active_conn=100/100)",
            "PoolTimeoutException: failed acquiring DB connection after 5000ms",
        ),
    )

    results = retriever.retrieve_for_incident(incident, top_k=4)
    assert len(results) >= 2
    top_doc_ids = [item.chunk.doc_id for item in results]
    assert top_doc_ids[0] == "SOP-001"
    combined_content = "\n".join(item.chunk.content for item in results)
    assert "pg_stat_activity" in combined_content
    assert all(item.metadata_boost > 0 for item in results if item.chunk.doc_id == "SOP-001")


def test_retriever_finds_guides_for_cascading_triage_and_dependency_queries() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)

    triage_hits = retriever.retrieve(
        "nguyên tắc phân biệt dịch vụ lỗi gốc tầng hạ tầng và sự cố lan truyền dây chuyền",
        top_k=3,
    )
    assert any(item.chunk.doc_id == "GUIDE-001" for item in triage_hits)

    topo_hits = retriever.retrieve(
        "đồ thị phụ thuộc sync_http cache_tcp db_pool và ngưỡng active_conn evicted_keys",
        top_k=3,
    )
    assert any(item.chunk.doc_id == "GUIDE-002" for item in topo_hits)


def test_prompt_builder_enforces_pii_masking_citations_and_budget() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    incident = IncidentContext(
        incident_id="INC-20261224-099",
        title="Lỗi truy vấn cho công dân id=001200889911",
        severity="HIGH",
        error_category="DB_POOL_EXHAUSTION",
        root_cause_service="core-database",
        impacted_services=("query-service",),
        blast_radius=("api-gateway", "query-service"),
        suspected_cause="Kết nối postgresql://ailog_admin:Secret123@db:5432/app bị treo",
        runbook_id="SOP-001",
        anomaly_score=0.91,
        window_start="2026-12-24T09:00:00+07:00",
        window_end="2026-12-24T09:05:00+07:00",
        representative_logs=(
            "Lookup id=001200889911 failed with Authorization: Basic dXNlcjpwYXNz",
            "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.sig123 failed",
            "Lookup id=001200889911 failed with Authorization: Basic dXNlcjpwYXNz",
        ),
    )

    chunks = retriever.retrieve_for_incident(incident, top_k=4)
    full_builder = PromptBuilder(max_context_chars=6000)
    full_prompt = full_builder.build(incident, chunks)

    assert "001200889911" not in full_prompt.user_prompt
    assert "Secret123" not in full_prompt.user_prompt
    assert "dXNlcjpwYXNz" not in full_prompt.user_prompt
    assert "eyJhbGciOiJIUzI1NiJ9" not in full_prompt.user_prompt
    assert "<MASKED_ID_12>" in full_prompt.user_prompt
    assert "<MASKED_BASIC_AUTH>" in full_prompt.user_prompt
    assert "<MASKED_SECRET>" in full_prompt.user_prompt
    assert "<MASKED_JWT>" in full_prompt.user_prompt
    assert len(full_prompt.citations) >= 1
    for cid in full_prompt.citations:
        assert f"[{cid}]" in full_prompt.user_prompt
    assert full_prompt.estimated_tokens > 0

    tight_budget = 900
    tight_builder = PromptBuilder(max_context_chars=tight_budget)
    tight_prompt = tight_builder.build(incident, chunks)
    assert tight_prompt.truncated is True
    assert len(tight_prompt.user_prompt) <= tight_budget
