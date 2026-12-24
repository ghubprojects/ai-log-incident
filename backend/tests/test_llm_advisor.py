"""Kiểm thử đơn vị cho LocalAdvisorEngine (chế độ .gguf nội bộ & Structured RAG Fallback)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from app.llm_advisor import (
    AdvisorConfig,
    IncidentContext,
    KnowledgeRetriever,
    LocalAdvisorEngine,
)
from app.llm_advisor.engine import LlamaCppBackend, _parse_llm_output
from tests.conftest import PROJECT_ROOT

KNOWLEDGE_BASE_DIR = PROJECT_ROOT / "knowledge_base"


class _StubGGUFBackend:
    def __init__(
        self,
        response_text: str = "",
        *,
        sleep_seconds: float = 0.0,
        raise_error: Exception | None = None,
        model_name: str = "mock-qwen2.5-1.5b.gguf",
    ) -> None:
        self._response_text = response_text
        self._sleep_seconds = sleep_seconds
        self._raise_error = raise_error
        self._model_name = model_name

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> str:
        if self._sleep_seconds > 0:
            time.sleep(self._sleep_seconds)
        if self._raise_error is not None:
            raise self._raise_error
        return self._response_text


def _sample_db_incident() -> IncidentContext:
    return IncidentContext(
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
        window_start="2026-12-24T09:00:00+07:00",
        window_end="2026-12-24T09:05:00+07:00",
        representative_logs=(
            "FATAL: remaining connection slots are reserved (active_conn=100/100)",
            "PoolTimeoutException: failed acquiring DB connection after 5000ms",
        ),
    )


def test_structured_fallback_when_gguf_missing_produces_grounded_vietnamese_advice(
    tmp_path: Path,
) -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    missing_gguf = tmp_path / "models" / "not-downloaded.gguf"
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, model_file=missing_gguf),
    )

    result = engine.advise(_sample_db_incident())

    assert result.advisor_mode == "structured_fallback"
    assert result.fallback_reason == "model_file_missing"
    assert result.model_name == "structured-rag-v1"
    assert result.latency_ms >= 0.0
    assert any(cit.doc_id == "SOP-001" for cit in result.citations)
    assert len(result.recommended_steps) >= 3
    joined_steps = "\n".join(result.recommended_steps)
    assert "pg_stat_activity" in joined_steps or "SOP-001" in joined_steps


def test_structured_fallback_disabled_and_pii_safety() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=False, model_file=None),
    )
    sensitive_incident = IncidentContext(
        incident_id="INC-20261224-002",
        title="Lỗi lạ trên dịch vụ mới id=001200889911",
        severity="MEDIUM",
        error_category="UNKNOWN",
        root_cause_service="custom-worker",
        suspected_cause=(
            "Lỗi kết nối postgresql://ailog_admin:SuperSecret@db:5432/app "
            "Authorization: Basic dXNlcjpwYXNz"
        ),
        representative_logs=(
            "CustomWorkerError token=secret_xyz id=001200889911",
        ),
    )

    result = engine.advise(sensitive_incident)

    assert result.advisor_mode == "structured_fallback"
    assert result.fallback_reason == "llm_disabled"
    assert len(result.recommended_steps) >= 2

    combined_output = "\n".join(
        [
            result.summary,
            result.root_cause_explanation,
            *result.recommended_steps,
            result.raw_response,
        ]
    )
    for leaked in ("001200889911", "SuperSecret", "dXNlcjpwYXNz", "secret_xyz"):
        assert leaked not in combined_output


def test_local_gguf_backend_success_parses_three_sections_and_citations() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    mock_response = (
        "1. Tóm tắt sự cố:\n"
        "Sự cố xác thực tại auth-service gây lỗi HTTP 502 trên api-gateway [SOP-002#sec-1]. "
        "Tránh lộ mã 001200889911 hoặc password=MySecret123.\n\n"
        "2. Phân tích nguyên nhân gốc & lan truyền:\n"
        "Kho chứng thư số keystore trên auth-service gặp lỗi chữ ký khiến api-gateway "
        "trả lỗi dây chuyền [SOP-002#sec-2].\n\n"
        "3. Các bước kiểm tra và khắc phục ưu tiên:\n"
        "1. Kiểm tra tính toàn vẹn keystore và chứng thư số trên auth-service [SOP-002#sec-3].\n"
        "2. Nạp lại chứng thư hợp lệ và theo dõi tỷ lệ lỗi trên Redis [SOP-002#sec-3].\n"
    )
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=2.0),
        backend=_StubGGUFBackend(mock_response),
    )
    incident = IncidentContext(
        incident_id="INC-20261224-003",
        title="Lỗi xác thực chữ ký số tại auth-service",
        severity="HIGH",
        error_category="AUTH_FAILURE",
        root_cause_service="auth-service",
        impacted_services=("api-gateway",),
        blast_radius=("api-gateway",),
        runbook_id="SOP-002",
        anomaly_score=0.88,
        representative_logs=("SignatureVerificationError: keystore verify_failed",),
    )

    result = engine.advise(incident)

    assert result.advisor_mode == "local_gguf"
    assert result.model_name == "mock-qwen2.5-1.5b.gguf"
    assert result.fallback_reason is None
    assert "auth-service" in result.summary
    assert "keystore" in result.root_cause_explanation.lower()
    assert len(result.recommended_steps) == 2
    assert "[SOP-002#sec-3]" in result.recommended_steps[0]
    assert "001200889911" not in result.raw_response
    assert "MySecret123" not in result.raw_response
    assert "<MASKED_ID_12>" in result.summary
    assert "<MASKED_SECRET>" in result.summary


def test_local_gguf_timeout_degrades_gracefully_to_structured_fallback() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    slow_backend = _StubGGUFBackend("Chậm", sleep_seconds=0.4)
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=0.05),
        backend=slow_backend,
    )

    t0 = time.perf_counter()
    result = engine.advise(_sample_db_incident())
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.35
    assert result.advisor_mode == "structured_fallback"
    assert result.fallback_reason == "llm_timeout"
    assert len(result.recommended_steps) >= 3
    assert any(cit.doc_id == "SOP-001" for cit in result.citations)


def test_local_gguf_runtime_error_degrades_gracefully_to_structured_fallback() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    broken_backend = _StubGGUFBackend(raise_error=RuntimeError("CPU memory limit"))
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=2.0),
        backend=broken_backend,
    )

    result = engine.advise(_sample_db_incident())

    assert result.advisor_mode == "structured_fallback"
    assert result.fallback_reason == "llm_runtime_error"
    assert len(result.recommended_steps) >= 3
    assert any(cit.doc_id == "SOP-001" for cit in result.citations)


def test_advisor_status_reports_modes_and_knowledge_counts(tmp_path: Path) -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)

    missing_engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, model_file=tmp_path / "missing.gguf"),
    )
    missing_status = missing_engine.get_status()
    assert missing_status.active_mode == "structured_fallback"
    assert missing_status.reason == "model_file_missing"
    assert missing_status.knowledge_documents >= 7
    assert missing_status.knowledge_chunks >= 20

    disabled_engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=False, model_file=None),
    )
    assert disabled_engine.get_status().reason == "llm_disabled"

    ready_engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True),
        backend=_StubGGUFBackend("OK"),
    )
    ready_status = ready_engine.get_status()
    assert ready_status.active_mode == "local_gguf"
    assert ready_status.model_available is True
    assert ready_status.runtime_available is True
    assert ready_status.reason == "ok"


def test_local_advisor_serializes_concurrent_calls_and_llamacpp_uses_rlock(
    tmp_path: Path,
) -> None:
    class _ConcurrencyTrackingBackend:
        def __init__(self) -> None:
            self._guard = threading.Lock()
            self.active_calls = 0
            self.max_concurrent_calls = 0
            self.total_calls = 0

        @property
        def model_name(self) -> str:
            return "mock-concurrent.gguf"

        def generate(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ) -> str:
            with self._guard:
                self.active_calls += 1
                self.total_calls += 1
                if self.active_calls > self.max_concurrent_calls:
                    self.max_concurrent_calls = self.active_calls
            try:
                time.sleep(0.08)
                return (
                    "1. Tóm tắt sự cố:\n"
                    "Tóm tắt chuẩn [SOP-001#sec-1].\n\n"
                    "2. Phân tích nguyên nhân gốc & lan truyền:\n"
                    "Phân tích chuẩn [SOP-001#sec-2].\n\n"
                    "3. Các bước kiểm tra và khắc phục ưu tiên:\n"
                    "1. Kiểm tra pg_stat_activity [SOP-001#sec-3].\n"
                )
            finally:
                with self._guard:
                    self.active_calls -= 1

    backend_instance = LlamaCppBackend(tmp_path / "dummy.gguf")
    assert isinstance(backend_instance._lock, type(threading.RLock()))

    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    tracking_backend = _ConcurrencyTrackingBackend()
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=0.02),
        backend=tracking_backend,
    )

    try:
        # Gây timeout trước, sau đó gọi đồng thời từ nhiều luồng ngay lập tức
        timed_out = engine.advise(_sample_db_incident())
        assert timed_out.fallback_reason == "llm_timeout"

        engine._config = AdvisorConfig(enabled=True, timeout_seconds=2.0)
        results: list[str] = []
        result_lock = threading.Lock()

        def _worker() -> None:
            res = engine.advise(_sample_db_incident())
            with result_lock:
                results.append(res.advisor_mode)

        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(results) == 4
        assert all(mode == "local_gguf" for mode in results)
        assert tracking_backend.max_concurrent_calls == 1
        assert tracking_backend.total_calls == 5
    finally:
        engine.close()


def test_local_advisor_stream_yields_sanitized_chunks_and_done_result() -> None:
    class _StreamingStubBackend:
        @property
        def model_name(self) -> str:
            return "mock-stream-qwen.gguf"

        def generate(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ) -> str:
            raise AssertionError("Phải ưu tiên generate_stream khi backend hỗ trợ")

        def generate_stream(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ):
            parts = [
                "1. Tóm tắt sự cố:\n",
                "Cạn kiệt pool core-database cho mã 001200",
                "889911 [SOP-001#sec-1].\n\n",
                "2. Phân tích nguyên nhân gốc & lan truyền:\n",
                "Giao dịch giữ khóa lâu làm nghẽn query-service [SOP-001#sec-2].\n\n",
                "3. Các bước kiểm tra và khắc phục ưu tiên:\n",
                "1. Kiểm tra pg_stat_activity [SOP-001#sec-3].\n",
            ]
            yield from parts

    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=2.0),
        backend=_StreamingStubBackend(),
    )
    try:
        events = list(engine.advise_stream(_sample_db_incident()))
        assert events[0]["event"] == "start"
        assert events[0]["data"]["advisor_mode"] == "local_gguf"

        chunk_events = [ev for ev in events if ev["event"] == "chunk"]
        assert len(chunk_events) >= 3
        for ev in chunk_events:
            assert "001200889911" not in ev["data"]["text"]

        assert events[-1]["event"] == "done"
        final_res = events[-1]["data"]
        assert final_res.advisor_mode == "local_gguf"
        assert "001200889911" not in final_res.summary
        assert "<MASKED_ID_12>" in final_res.summary
        assert len(final_res.recommended_steps) == 1
        assert "[SOP-001#sec-3]" in final_res.recommended_steps[0]
    finally:
        engine.close()


def test_local_advisor_stream_cancels_worker_on_early_close() -> None:
    class _LongStreamBackend:
        def __init__(self) -> None:
            self.chunks_emitted = 0

        @property
        def model_name(self) -> str:
            return "mock-long-stream.gguf"

        def generate(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ) -> str:
            return ""

        def generate_stream(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            max_tokens: int,
            temperature: float,
        ):
            for idx in range(50):
                time.sleep(0.02)
                self.chunks_emitted += 1
                yield f"Mảnh {idx} "

    backend = _LongStreamBackend()
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=2.0),
        backend=backend,
    )
    try:
        gen = engine.advise_stream(_sample_db_incident())
        start_ev = next(gen)
        assert start_ev["event"] == "start"
        first_chunk = next(gen)
        assert first_chunk["event"] == "chunk"
        gen.close()

        time.sleep(0.12)
        assert backend.chunks_emitted < 10
    finally:
        engine.close()


def test_local_advisor_stream_timeout_falls_back_when_no_token_arrives() -> None:
    retriever = KnowledgeRetriever(KNOWLEDGE_BASE_DIR)
    slow_backend = _StubGGUFBackend("Chậm", sleep_seconds=0.3)
    engine = LocalAdvisorEngine(
        retriever=retriever,
        config=AdvisorConfig(enabled=True, timeout_seconds=0.05),
        backend=slow_backend,
    )
    try:
        events = list(engine.advise_stream(_sample_db_incident()))
        assert events[0]["event"] == "start"
        assert events[-1]["event"] == "done"
        final_res = events[-1]["data"]
        assert final_res.advisor_mode == "structured_fallback"
        assert final_res.fallback_reason == "llm_timeout"
    finally:
        engine.close()


def test_parse_llm_output_groups_fenced_code_blocks_inside_steps() -> None:
    sample_output = (
        "1. Tóm tắt sự cố:\n"
        "Bộ nhớ đệm redis-cache chạm ngưỡng maxmemory gây loại bỏ khóa hàng loạt.\n\n"
        "2. Phân tích nguyên nhân gốc & lan truyền:\n"
        "redis-cache đầy bộ nhớ làm auth-service và query-service quá tải.\n\n"
        "3. Các bước kiểm tra và khắc phục ưu tiên:\n"
        "1. **Bước 1 – Kiểm tra mức tiêu thụ bộ nhớ và tỷ lệ loại bỏ khóa:**\n"
        "```bash\n"
        "redis-cli INFO memory\n"
        "redis-cli INFO stats | grep evicted_keys\n"
        "```\n"
        "2. **Bước 2 – Rà soát các nhóm khóa chiếm dung lượng lớn không có TTL:**\n"
        "```bash\n"
        "redis-cli --bigkeys\n"
        "```\n"
        "3. Bước\n"
    )
    summary, explanation, steps = _parse_llm_output(
        sample_output,
        fallback_summary="fb",
        fallback_explanation="fb",
        fallback_steps=("fb",),
    )

    assert "redis-cache" in summary
    assert "auth-service" in explanation
    assert len(steps) == 2
    assert all(not s.startswith("```") for s in steps)
    assert all(s.strip() != "Bước" for s in steps)
    assert "redis-cli INFO memory" in steps[0]
    assert "redis-cli INFO stats | grep evicted_keys" in steps[0]
    assert "Bước 2" in steps[1]
    assert "redis-cli --bigkeys" in steps[1]
