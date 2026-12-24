"""Động cơ tư vấn sự cố nội bộ: hỗ trợ Local LLM (.gguf thuần CPU) & Structured RAG Fallback."""

from __future__ import annotations

import importlib.util
import logging
import queue
import re
import threading
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.ingestion.sanitizer import default_sanitizer
from app.llm_advisor.prompts import IncidentContext, PromptBuilder
from app.llm_advisor.retriever import KnowledgeRetriever, RetrievedChunk

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AdvisorConfig:
    """Tham số cấu hình cho động cơ tư vấn sự cố nội bộ (100% Offline, thuần CPU)."""

    enabled: bool = True
    model_file: Path | None = None
    n_ctx: int = 4096
    n_threads: int = 4
    max_tokens: int = 768
    temperature: float = 0.2
    timeout_seconds: float = 180.0
    top_k_chunks: int = 4


@dataclass(frozen=True)
class AdvisorCitation:
    """Thông tin trích dẫn tài liệu SOP hoặc hướng dẫn kỹ thuật."""

    chunk_id: str
    doc_id: str
    title: str
    section_heading: str
    score: float


@dataclass(frozen=True)
class IncidentAdviceResult:
    """Kết quả tư vấn xử lý sự cố đã chuẩn hóa cho API và giao diện giám sát."""

    incident_id: str
    summary: str
    root_cause_explanation: str
    recommended_steps: tuple[str, ...]
    citations: tuple[AdvisorCitation, ...]
    advisor_mode: str
    model_name: str
    latency_ms: float
    raw_response: str
    fallback_reason: str | None = None


@dataclass(frozen=True)
class AdvisorStatus:
    """Trạng thái sẵn sàng của phân hệ tư vấn AI nội bộ."""

    enabled: bool
    active_mode: str
    model_file: str | None
    model_available: bool
    runtime_available: bool
    knowledge_documents: int
    knowledge_chunks: int
    reason: str


class LocalLLMBackend(Protocol):
    """Giao diện trừu tượng cho backend suy luận mô hình ngôn ngữ nội bộ."""

    @property
    def model_name(self) -> str: ...

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> str: ...


def is_llama_cpp_available() -> bool:
    """Kiểm tra thư viện `llama_cpp` có sẵn trong môi trường Python hay không."""
    return importlib.util.find_spec("llama_cpp") is not None


class LlamaCppBackend:
    """Backend chạy tệp `.gguf` lượng tử hóa thuần CPU thông qua `llama-cpp-python`."""

    def __init__(
        self,
        model_file: Path,
        *,
        n_ctx: int = 4096,
        n_threads: int = 4,
    ) -> None:
        self._model_file = model_file
        self._n_ctx = max(512, n_ctx)
        self._n_threads = max(1, n_threads)
        self._lock = threading.RLock()
        self._llm: Any = None

    @property
    def model_name(self) -> str:
        """Tên tệp trọng số GGUF nội bộ đang cấu hình."""
        return self._model_file.name

    def _ensure_loaded(self) -> Any:
        if self._llm is not None:
            return self._llm
        with self._lock:
            if self._llm is not None:
                return self._llm
            if not self._model_file.is_file():
                raise FileNotFoundError(
                    f"Không tìm thấy tệp mô hình GGUF nội bộ: {self._model_file}"
                )
            from llama_cpp import Llama

            self._llm = Llama(
                model_path=str(self._model_file),
                n_ctx=self._n_ctx,
                n_batch=512,
                n_threads=self._n_threads,
                n_gpu_layers=0,
                verbose=False,
            )
            return self._llm

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> str:
        """Sinh phản hồi tiếng Việt từ cặp system/user prompt theo chế độ chat completion."""
        with self._lock:
            llm = self._ensure_loaded()
            response = llm.create_chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=max(64, max_tokens),
                temperature=max(0.0, temperature),
            )
        choices = response.get("choices") or []
        if not choices:
            return ""
        message = choices[0].get("message") or {}
        return str(message.get("content", "")).strip()

    def generate_stream(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> Iterator[str]:
        """Sinh phản hồi theo luồng từng token từ mô hình GGUF nội bộ."""
        with self._lock:
            llm = self._ensure_loaded()
            stream = llm.create_chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=max(64, max_tokens),
                temperature=max(0.0, temperature),
                stream=True,
            )
            try:
                for chunk in stream:
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        yield str(piece)
            finally:
                close_fn = getattr(stream, "close", None)
                if callable(close_fn):
                    close_fn()


def _clean_markdown_line(text: str) -> str:
    return " ".join(text.replace("**", "").split()).strip()


def _extract_steps_from_chunks(
    retrieved: Sequence[RetrievedChunk],
    *,
    max_steps: int = 5,
) -> tuple[str, ...]:
    """Trích xuất các bước kiểm tra & khắc phục kèm trích dẫn nguồn từ kết quả RAG."""
    if not retrieved:
        return ()

    prioritized = sorted(
        retrieved,
        key=lambda item: (
            0
            if any(
                kw in item.chunk.section_heading.lower()
                for kw in ("khắc phục", "bước", "ứng phó")
            )
            else 1,
            -item.score,
            item.chunk.chunk_id,
        ),
    )

    steps: list[str] = []
    seen_bodies: set[str] = set()

    for item in prioritized:
        chunk = item.chunk
        lines = chunk.content.splitlines()
        current_parts: list[str] = []

        def _flush_step(parts: list[str], chunk_id: str) -> None:
            if not parts:
                return
            joined = _clean_markdown_line(" ".join(parts))
            joined = re.sub(r"^\d+\.\s*", "", joined).strip()
            if not joined:
                return
            if len(joined) > 260:
                joined = f"{joined[:257].rstrip()}..."
            dedup_key = joined.lower()
            if dedup_key in seen_bodies:
                return
            seen_bodies.add(dedup_key)
            steps.append(f"{joined} [{chunk_id}]")

        for raw_line in lines:
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("```"):
                continue
            if re.match(r"^\d+\.\s+", stripped):
                _flush_step(current_parts, chunk.chunk_id)
                if len(steps) >= max_steps:
                    return tuple(steps)
                current_parts = [stripped]
            elif current_parts:
                detail = stripped[2:].strip() if stripped.startswith("- ") else stripped
                if detail:
                    current_parts.append(detail)

        _flush_step(current_parts, chunk.chunk_id)
        if len(steps) >= max_steps:
            return tuple(steps)

    return tuple(steps)


def _strip_heading_prefix(line: str) -> str:
    cleaned = line.strip()
    cleaned = re.sub(r"^#{1,6}\s*", "", cleaned)
    cleaned = cleaned.replace("**", "")
    return cleaned.strip()


def _parse_llm_output(
    text: str,
    *,
    fallback_summary: str,
    fallback_explanation: str,
    fallback_steps: tuple[str, ...],
) -> tuple[str, str, tuple[str, ...]]:
    """Phân tách văn bản phản hồi của LLM thành 3 phần chuẩn; tự điền phần thiếu từ RAG."""
    section_map: dict[str, list[str]] = {
        "summary": [],
        "cause": [],
        "steps": [],
    }
    current_key: str | None = None

    for raw_line in text.splitlines():
        heading_probe = _strip_heading_prefix(raw_line).lower()
        heading_left = heading_probe.split(":", 1)[0].strip()
        is_heading_line = (
            raw_line.lstrip().startswith("#")
            or heading_probe.endswith(":")
            or (":" in heading_probe and len(heading_left) <= 55)
            or (len(heading_probe) <= 55 and not heading_probe.endswith("."))
        )
        if is_heading_line:
            if re.match(r"^(?:\(?\d+\)?[.)]\s*|[-*]\s*)?tóm tắt\b", heading_left):
                current_key = "summary"
                trailing = raw_line.split(":", 1)[1].strip() if ":" in raw_line else ""
                if trailing:
                    section_map["summary"].append(trailing)
                continue
            if re.match(
                r"^(?:\(?\d+\)?[.)]\s*|[-*]\s*)?(?:phân tích|nguyên nhân)\b",
                heading_left,
            ):
                current_key = "cause"
                trailing = raw_line.split(":", 1)[1].strip() if ":" in raw_line else ""
                if trailing:
                    section_map["cause"].append(trailing)
                continue
            if re.match(
                r"^(?:\(?\d+\)?[.)]\s*|[-*]\s*)?(?:các bước|hướng xử lý|khuyến nghị|khắc phục)\b",
                heading_left,
            ):
                current_key = "steps"
                trailing = raw_line.split(":", 1)[1].strip() if ":" in raw_line else ""
                if trailing:
                    section_map["steps"].append(trailing)
                continue

        target = current_key or "summary"
        if raw_line.strip():
            section_map[target].append(raw_line.strip())

    parsed_summary = "\n".join(section_map["summary"]).strip() or fallback_summary
    parsed_cause = "\n".join(section_map["cause"]).strip() or fallback_explanation

    parsed_steps: list[str] = []
    in_code_block = False
    has_numbered_step = False
    current_parts: list[str] = []
    code_lines: list[str] = []

    def _flush_step() -> None:
        if not current_parts:
            return
        combined = "\n".join(current_parts).strip()
        if combined:
            is_stub = bool(
                re.match(
                    r"^\*{0,2}\s*(?:bước|step)?\s*\d*\s*[:.–-]*\*{0,2}$",
                    combined,
                    re.IGNORECASE,
                )
            )
            alnum_len = len(re.sub(r"[^\w]+", "", combined))
            if not is_stub and alnum_len >= 8:
                parsed_steps.append(combined)
        current_parts.clear()

    def _attach_code_block() -> None:
        if not code_lines:
            return
        block = "```\n" + "\n".join(code_lines) + "\n```"
        if current_parts:
            current_parts.append(block)
        else:
            current_parts.append(block)
        code_lines.clear()

    for line in section_map["steps"]:
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_code_block:
                in_code_block = True
                code_lines.clear()
            else:
                in_code_block = False
                _attach_code_block()
            continue

        if in_code_block:
            code_lines.append(line)
            continue

        is_numbered = bool(
            re.match(r"^(?:\*{0,2}\s*\d+[.)]\s+|\*{0,2}\s*Bước\s+\d+\b)", stripped, re.IGNORECASE)
        )
        is_bullet = bool(re.match(r"^[-*•]\s+", stripped))

        if is_numbered:
            has_numbered_step = True
            _flush_step()
            cleaned = re.sub(r"^\*{1,2}\s*(?=\d+[.)])", "", stripped)
            cleaned = re.sub(r"^\d+[.)]\s*", "", cleaned).strip()
            if cleaned:
                current_parts.append(cleaned)
        elif is_bullet and not has_numbered_step:
            _flush_step()
            cleaned = re.sub(r"^[-*•]\s*", "", stripped).strip()
            if cleaned:
                current_parts.append(cleaned)
        elif stripped:
            if not current_parts:
                current_parts.append(stripped)
            else:
                current_parts.append(stripped)

    if code_lines:
        _attach_code_block()
    _flush_step()

    final_steps = tuple(parsed_steps[:6]) if parsed_steps else fallback_steps
    return parsed_summary, parsed_cause, final_steps


class LocalAdvisorEngine:
    """Điều phối RAG nội bộ, PromptBuilder và Local LLM (hoặc Structured Fallback)."""

    def __init__(
        self,
        *,
        retriever: KnowledgeRetriever,
        prompt_builder: PromptBuilder | None = None,
        config: AdvisorConfig | None = None,
        backend: LocalLLMBackend | None = None,
    ) -> None:
        self._retriever = retriever
        self._prompt_builder = prompt_builder or PromptBuilder()
        self._config = config or AdvisorConfig()
        self._injected_backend = backend
        self._default_backend: LlamaCppBackend | None = None
        self._backend_lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None

    def get_status(self) -> AdvisorStatus:
        """Trả về trạng thái cấu hình, tệp trọng số `.gguf` và kho tri thức hiện hành."""
        model_path_str = (
            str(self._config.model_file) if self._config.model_file is not None else None
        )
        if not self._config.enabled:
            return AdvisorStatus(
                enabled=False,
                active_mode="structured_fallback",
                model_file=model_path_str,
                model_available=bool(
                    self._config.model_file and self._config.model_file.is_file()
                ),
                runtime_available=is_llama_cpp_available(),
                knowledge_documents=self._retriever.document_count,
                knowledge_chunks=self._retriever.chunk_count,
                reason="llm_disabled",
            )

        if self._injected_backend is not None:
            return AdvisorStatus(
                enabled=True,
                active_mode="local_gguf",
                model_file=self._injected_backend.model_name,
                model_available=True,
                runtime_available=True,
                knowledge_documents=self._retriever.document_count,
                knowledge_chunks=self._retriever.chunk_count,
                reason="ok",
            )

        model_available = bool(
            self._config.model_file is not None and self._config.model_file.is_file()
        )
        runtime_available = is_llama_cpp_available()

        if not model_available:
            return AdvisorStatus(
                enabled=True,
                active_mode="structured_fallback",
                model_file=model_path_str,
                model_available=False,
                runtime_available=runtime_available,
                knowledge_documents=self._retriever.document_count,
                knowledge_chunks=self._retriever.chunk_count,
                reason="model_file_missing",
            )

        if not runtime_available:
            return AdvisorStatus(
                enabled=True,
                active_mode="structured_fallback",
                model_file=model_path_str,
                model_available=True,
                runtime_available=False,
                knowledge_documents=self._retriever.document_count,
                knowledge_chunks=self._retriever.chunk_count,
                reason="llama_cpp_not_installed",
            )

        return AdvisorStatus(
            enabled=True,
            active_mode="local_gguf",
            model_file=model_path_str,
            model_available=True,
            runtime_available=True,
            knowledge_documents=self._retriever.document_count,
            knowledge_chunks=self._retriever.chunk_count,
            reason="ok",
        )

    def _resolve_backend(self) -> LocalLLMBackend:
        if self._injected_backend is not None:
            return self._injected_backend
        with self._backend_lock:
            if self._default_backend is None:
                if self._config.model_file is None:
                    raise FileNotFoundError("Chưa cấu hình đường dẫn tệp mô hình GGUF.")
                self._default_backend = LlamaCppBackend(
                    self._config.model_file,
                    n_ctx=self._config.n_ctx,
                    n_threads=self._config.n_threads,
                )
            return self._default_backend

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._backend_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="local-llm",
                )
            return self._executor

    def close(self) -> None:
        """Giải phóng ThreadPoolExecutor dùng chung cho suy luận Local LLM."""
        with self._backend_lock:
            if self._executor is not None:
                self._executor.shutdown(wait=False, cancel_futures=True)
                self._executor = None

    def _build_structured_sections(
        self,
        incident: IncidentContext,
        retrieved: Sequence[RetrievedChunk],
        citations: Sequence[AdvisorCitation],
    ) -> tuple[str, str, tuple[str, ...], str]:
        safe_title = default_sanitizer.sanitize(incident.title).sanitized_message
        safe_cause = (
            default_sanitizer.sanitize(incident.suspected_cause).sanitized_message
            if incident.suspected_cause
            else "Chưa có kết luận nguyên nhân sơ bộ từ RCA"
        )
        root_service = incident.root_cause_service or "chưa xác định"
        category = incident.error_category or "UNKNOWN"
        score_text = (
            f"{incident.anomaly_score:.2f}" if incident.anomaly_score is not None else "N/A"
        )
        primary_ref = f" [{citations[0].chunk_id}]" if citations else ""

        summary = (
            f"Sự cố {incident.incident_id} ({incident.severity}, điểm bất thường {score_text}): "
            f"{safe_title}. Lõi ML/RCA khoanh vùng dịch vụ gốc `{root_service}` "
            f"thuộc nhóm lỗi `{category}`.{primary_ref}"
        )

        impacted_str = ", ".join(incident.impacted_services) or "không ghi nhận thêm"
        blast_str = ", ".join(incident.blast_radius) or "chưa ghi nhận lan truyền"
        explanation_parts = [
            f"- Dịch vụ nghi ngờ gây lỗi gốc: `{root_service}` ({category}).",
            f"- Tác động quan sát được: {impacted_str}; phạm vi lan truyền: {blast_str}.",
            f"- Nhận định kỹ thuật từ RCA: {safe_cause}.",
        ]

        context_hits = [
            item
            for item in retrieved
            if any(
                kw in item.chunk.section_heading.lower()
                for kw in ("nguyên nhân", "triệu chứng", "phân biệt", "phụ thuộc")
            )
        ][:2]
        for item in context_hits:
            snippet = _clean_markdown_line(
                default_sanitizer.sanitize(item.chunk.content).sanitized_message
            )
            if len(snippet) > 220:
                snippet = f"{snippet[:217].rstrip()}..."
            explanation_parts.append(
                f"- Tham chiếu {item.chunk.section_heading}: {snippet} [{item.chunk.chunk_id}]"
            )

        root_cause_explanation = "\n".join(explanation_parts)

        extracted_steps = _extract_steps_from_chunks(retrieved)
        if extracted_steps:
            recommended_steps = extracted_steps
        else:
            guide_ref = f" [{citations[0].chunk_id}]" if citations else ""
            recommended_steps = (
                f"Kiểm tra nhật ký mức ERROR/CRITICAL gần nhất trên dịch vụ `{root_service}` "
                f"và xác nhận tình trạng tài nguyên (CPU, RAM, kết nối).{guide_ref}",
                f"Rà soát các dịch vụ phụ thuộc liên quan ({blast_str}) theo trình tự "
                f"từ tầng hạ tầng tới tầng biên.{guide_ref}",
                "Thu thập mẫu lỗi chuẩn hóa (`template_id`) và bổ sung SOP chuyên biệt nếu đây "
                "là dạng sự cố mới chưa có trong kho tri thức.",
            )

        raw_lines = [
            "1. Tóm tắt sự cố:",
            summary,
            "",
            "2. Phân tích nguyên nhân gốc & lan truyền:",
            root_cause_explanation,
            "",
            "3. Các bước kiểm tra và khắc phục ưu tiên:",
            *[f"{idx}. {step}" for idx, step in enumerate(recommended_steps, start=1)],
        ]
        return summary, root_cause_explanation, recommended_steps, "\n".join(raw_lines)

    def _prepare_advice_inputs(
        self,
        incident: IncidentContext,
        *,
        top_k: int | None = None,
    ) -> tuple[
        Any,
        tuple[AdvisorCitation, ...],
        tuple[str, str, tuple[str, ...], str],
    ]:
        k = top_k if top_k is not None else self._config.top_k_chunks
        retrieved = self._retriever.retrieve_for_incident(incident, top_k=k)
        prompt = self._prompt_builder.build(incident, retrieved)

        included_ids = set(prompt.citations)
        citations = tuple(
            AdvisorCitation(
                chunk_id=item.chunk.chunk_id,
                doc_id=item.chunk.doc_id,
                title=item.chunk.title,
                section_heading=item.chunk.section_heading,
                score=item.score,
            )
            for item in retrieved
            if item.chunk.chunk_id in included_ids
        )
        fallback_sections = self._build_structured_sections(incident, retrieved, citations)
        return prompt, citations, fallback_sections

    def advise(
        self,
        incident: IncidentContext,
        *,
        top_k: int | None = None,
    ) -> IncidentAdviceResult:
        """Truy hồi SOP/hướng dẫn liên quan và sinh tư vấn xử lý cho một sự cố đã gom gọn."""
        t0 = time.perf_counter()
        prompt, citations, (fb_summary, fb_explanation, fb_steps, fb_raw) = (
            self._prepare_advice_inputs(incident, top_k=top_k)
        )

        status = self.get_status()
        if status.active_mode == "local_gguf":
            try:
                backend = self._resolve_backend()
                future = self._get_executor().submit(
                    backend.generate,
                    prompt.system_prompt,
                    prompt.user_prompt,
                    max_tokens=self._config.max_tokens,
                    temperature=self._config.temperature,
                )
                try:
                    llm_raw = future.result(timeout=max(0.01, self._config.timeout_seconds))
                except TimeoutError:
                    future.cancel()
                    raise

                sanitized_llm = default_sanitizer.sanitize(llm_raw).sanitized_message.strip()
                if sanitized_llm:
                    summary, explanation, steps = _parse_llm_output(
                        sanitized_llm,
                        fallback_summary=fb_summary,
                        fallback_explanation=fb_explanation,
                        fallback_steps=fb_steps,
                    )
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    return IncidentAdviceResult(
                        incident_id=incident.incident_id,
                        summary=summary,
                        root_cause_explanation=explanation,
                        recommended_steps=steps,
                        citations=citations,
                        advisor_mode="local_gguf",
                        model_name=backend.model_name,
                        latency_ms=latency_ms,
                        raw_response=sanitized_llm,
                        fallback_reason=None,
                    )
                fallback_reason = "llm_empty_response"
            except TimeoutError:
                logger.warning(
                    "Local LLM vượt quá timeout (%.2fs) cho sự cố %s; chuyển sang fallback.",
                    self._config.timeout_seconds,
                    incident.incident_id,
                )
                fallback_reason = "llm_timeout"
            except Exception as exc:
                logger.warning(
                    "Local LLM gặp lỗi khi xử lý sự cố %s (%s); chuyển sang fallback.",
                    incident.incident_id,
                    exc,
                )
                fallback_reason = "llm_runtime_error"
        else:
            fallback_reason = status.reason

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return IncidentAdviceResult(
            incident_id=incident.incident_id,
            summary=fb_summary,
            root_cause_explanation=fb_explanation,
            recommended_steps=fb_steps,
            citations=citations,
            advisor_mode="structured_fallback",
            model_name="structured-rag-v1",
            latency_ms=latency_ms,
            raw_response=fb_raw,
            fallback_reason=fallback_reason,
        )

    def advise_stream(
        self,
        incident: IncidentContext,
        *,
        top_k: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Truy hồi SOP và phát từng mảnh phản hồi AI đã lọc PII theo luồng."""
        t0 = time.perf_counter()
        prompt, citations, (fb_summary, fb_explanation, fb_steps, fb_raw) = (
            self._prepare_advice_inputs(incident, top_k=top_k)
        )

        status = self.get_status()
        planned_model = (
            Path(status.model_file).name
            if status.active_mode == "local_gguf" and status.model_file
            else "structured-rag-v1"
        )
        yield {
            "event": "start",
            "data": {
                "incident_id": incident.incident_id,
                "advisor_mode": status.active_mode,
                "model_name": planned_model,
                "citations": [
                    {
                        "chunk_id": cit.chunk_id,
                        "doc_id": cit.doc_id,
                        "title": cit.title,
                        "section_heading": cit.section_heading,
                        "score": cit.score,
                    }
                    for cit in citations
                ],
            },
        }

        if status.active_mode == "local_gguf":
            cancel_event = threading.Event()
            future: Any = None
            try:
                backend = self._resolve_backend()
                token_queue: queue.Queue[tuple[str, Any]] = queue.Queue()

                def _stream_worker() -> None:
                    stream_iter: Any = None
                    try:
                        stream_fn = getattr(backend, "generate_stream", None)
                        if callable(stream_fn):
                            stream_iter = stream_fn(
                                prompt.system_prompt,
                                prompt.user_prompt,
                                max_tokens=self._config.max_tokens,
                                temperature=self._config.temperature,
                            )
                            for piece in stream_iter:
                                if cancel_event.is_set():
                                    break
                                if piece:
                                    token_queue.put(("chunk", str(piece)))
                        else:
                            if not cancel_event.is_set():
                                full_text = backend.generate(
                                    prompt.system_prompt,
                                    prompt.user_prompt,
                                    max_tokens=self._config.max_tokens,
                                    temperature=self._config.temperature,
                                )
                                if full_text and not cancel_event.is_set():
                                    token_queue.put(("chunk", str(full_text)))
                        token_queue.put(("end", None))
                    except Exception as exc:
                        token_queue.put(("error", exc))
                    finally:
                        close_fn = getattr(stream_iter, "close", None)
                        if callable(close_fn):
                            close_fn()

                future = self._get_executor().submit(_stream_worker)
                base_timeout = max(0.05, self._config.timeout_seconds)
                first_token_deadline = t0 + base_timeout
                total_deadline = t0 + max(base_timeout * 2.0, base_timeout + 60.0)
                received_any_token = False
                accumulated_raw = ""
                prev_sanitized = ""

                while True:
                    now = time.perf_counter()
                    if not received_any_token:
                        remaining = first_token_deadline - now
                        if remaining <= 0:
                            raise TimeoutError("Local LLM stream timed out before first token")
                    else:
                        total_remaining = total_deadline - now
                        if total_remaining <= 0:
                            if len(prev_sanitized.strip()) >= 80:
                                cancel_event.set()
                                break
                            raise TimeoutError("Local LLM stream exceeded total deadline")
                        remaining = min(total_remaining, base_timeout)

                    try:
                        kind, payload = token_queue.get(timeout=remaining)
                    except queue.Empty as exc:
                        if received_any_token and len(prev_sanitized.strip()) >= 80:
                            cancel_event.set()
                            break
                        raise TimeoutError("Local LLM stream timed out") from exc

                    if kind == "error":
                        raise payload
                    if kind == "end":
                        break
                    received_any_token = True
                    accumulated_raw += str(payload)
                    sanitized_so_far = default_sanitizer.sanitize(
                        accumulated_raw
                    ).sanitized_message
                    safe_delta = (
                        sanitized_so_far[len(prev_sanitized) :]
                        if sanitized_so_far.startswith(prev_sanitized)
                        else ""
                    )
                    prev_sanitized = sanitized_so_far
                    yield {
                        "event": "chunk",
                        "data": {
                            "delta": safe_delta,
                            "text": sanitized_so_far,
                        },
                    }

                sanitized_llm = default_sanitizer.sanitize(
                    accumulated_raw
                ).sanitized_message.strip()
                if sanitized_llm:
                    summary, explanation, steps = _parse_llm_output(
                        sanitized_llm,
                        fallback_summary=fb_summary,
                        fallback_explanation=fb_explanation,
                        fallback_steps=fb_steps,
                    )
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    yield {
                        "event": "done",
                        "data": IncidentAdviceResult(
                            incident_id=incident.incident_id,
                            summary=summary,
                            root_cause_explanation=explanation,
                            recommended_steps=steps,
                            citations=citations,
                            advisor_mode="local_gguf",
                            model_name=backend.model_name,
                            latency_ms=latency_ms,
                            raw_response=sanitized_llm,
                            fallback_reason=None,
                        ),
                    }
                    return
                fallback_reason = "llm_empty_response"
            except (TimeoutError, queue.Empty):
                logger.warning(
                    "Local LLM stream vượt quá timeout (%.2fs) cho sự cố %s; "
                    "chuyển sang fallback.",
                    self._config.timeout_seconds,
                    incident.incident_id,
                )
                fallback_reason = "llm_timeout"
            except Exception as exc:
                logger.warning(
                    "Local LLM stream gặp lỗi khi xử lý sự cố %s (%s); chuyển sang fallback.",
                    incident.incident_id,
                    exc,
                )
                fallback_reason = "llm_runtime_error"
            finally:
                cancel_event.set()
                if future is not None:
                    future.cancel()
        else:
            fallback_reason = status.reason

        yield {
            "event": "chunk",
            "data": {
                "delta": fb_raw,
                "text": fb_raw,
            },
        }
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        yield {
            "event": "done",
            "data": IncidentAdviceResult(
                incident_id=incident.incident_id,
                summary=fb_summary,
                root_cause_explanation=fb_explanation,
                recommended_steps=fb_steps,
                citations=citations,
                advisor_mode="structured_fallback",
                model_name="structured-rag-v1",
                latency_ms=latency_ms,
                raw_response=fb_raw,
                fallback_reason=fallback_reason,
            ),
        }
