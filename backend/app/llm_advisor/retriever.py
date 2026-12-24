"""Bộ truy hồi tri thức nội bộ 100% Offline (BM25 + TF-IDF + Metadata Boost)."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

if TYPE_CHECKING:
    from app.llm_advisor.prompts import IncidentContext


@dataclass(frozen=True)
class KnowledgeChunk:
    """Một phân đoạn tri thức (theo đề mục Markdown) trong `knowledge_base/`."""

    chunk_id: str
    doc_id: str
    doc_type: str
    title: str
    section_heading: str
    file_name: str
    error_category: str | None
    root_cause_service: str | None
    content: str


@dataclass(frozen=True)
class RetrievedChunk:
    """Kết quả truy hồi kèm điểm tổng hợp, điểm từ vựng và điểm ưu tiên metadata."""

    chunk: KnowledgeChunk
    score: float
    lexical_score: float
    metadata_boost: float


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for match in re.findall(r"\w+(?:-\w+)*", text.lower()):
        tokens.append(match)
        if "-" in match or "_" in match:
            for part in re.split(r"[-_]+", match):
                if part and part != match:
                    tokens.append(part)
    return tokens


def _extract_meta(content: str, key: str) -> str | None:
    match = re.search(rf"{re.escape(key)}[^:\n]*:\**\s*`([^`]+)`", content)
    return match.group(1).strip() if match else None


class MarkdownChunker:
    """Đọc và tách tài liệu Markdown trong `knowledge_base/` thành từng phân đoạn."""

    def load_file(self, file_path: Path) -> list[KnowledgeChunk]:
        """Tách một tệp SOP hoặc hướng dẫn kỹ thuật thành danh sách `KnowledgeChunk`."""
        raw_text = file_path.read_text(encoding="utf-8")
        lines = raw_text.splitlines()
        title = next(
            (line[2:].strip() for line in lines if line.strip().startswith("# ")),
            file_path.stem,
        )

        fallback_id = file_path.stem.split("_", 1)[0].upper()
        doc_id = (
            _extract_meta(raw_text, "runbook_id")
            or _extract_meta(raw_text, "guide_id")
            or fallback_id
        ).upper()
        error_category = _extract_meta(raw_text, "error_category")
        root_cause_service = _extract_meta(raw_text, "root_cause_service")
        doc_type = (
            "runbook"
            if ("runbooks" in file_path.parts or doc_id.startswith("SOP-"))
            else "guide"
        )

        sections: list[tuple[str, list[str]]] = []
        current_heading: str | None = None
        current_lines: list[str] = []

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## "):
                if current_heading is not None:
                    sections.append((current_heading, current_lines))
                current_heading = stripped[3:].strip()
                current_lines = []
            elif current_heading is not None:
                current_lines.append(line)

        if current_heading is not None:
            sections.append((current_heading, current_lines))

        if not sections:
            body = raw_text.strip()
            if not body:
                return []
            return [
                KnowledgeChunk(
                    chunk_id=f"{doc_id}#sec-1",
                    doc_id=doc_id,
                    doc_type=doc_type,
                    title=title,
                    section_heading="Nội dung tổng quát",
                    file_name=file_path.name,
                    error_category=error_category,
                    root_cause_service=root_cause_service,
                    content=body,
                )
            ]

        chunks: list[KnowledgeChunk] = []
        for idx, (heading, body_lines) in enumerate(sections, start=1):
            section_text = "\n".join(body_lines).strip()
            if not section_text:
                continue
            chunks.append(
                KnowledgeChunk(
                    chunk_id=f"{doc_id}#sec-{idx}",
                    doc_id=doc_id,
                    doc_type=doc_type,
                    title=title,
                    section_heading=heading,
                    file_name=file_path.name,
                    error_category=error_category,
                    root_cause_service=root_cause_service,
                    content=section_text,
                )
            )
        return chunks

    def load_directory(self, knowledge_base_dir: Path) -> list[KnowledgeChunk]:
        """Quét đệ quy toàn bộ tệp `.md` trong thư mục kho tri thức."""
        if not knowledge_base_dir.exists():
            return []
        chunks: list[KnowledgeChunk] = []
        for file_path in sorted(knowledge_base_dir.rglob("*.md")):
            chunks.extend(self.load_file(file_path))
        return chunks


class KnowledgeRetriever:
    """Bộ truy hồi lai nhẹ (BM25 + TF-IDF Cosine + Metadata Boost) chạy thuần CPU."""

    def __init__(
        self,
        knowledge_base_dir: Path | None = None,
        *,
        k1: float = 1.5,
        b: float = 0.75,
        chunker: MarkdownChunker | None = None,
    ) -> None:
        self._k1 = k1
        self._b = b
        self._chunker = chunker or MarkdownChunker()
        loaded = self._chunker.load_directory(knowledge_base_dir) if knowledge_base_dir else []
        self._chunks: tuple[KnowledgeChunk, ...] = tuple(loaded)

        self._doc_tokens: list[list[str]] = []
        self._doc_tfs: list[Counter[str]] = []
        self._idf: dict[str, float] = {}
        self._avg_doc_len: float = 0.0
        self._vectorizer: TfidfVectorizer | None = None
        self._tfidf_matrix = None

        if self._chunks:
            self._build_indices()

    @property
    def chunks(self) -> tuple[KnowledgeChunk, ...]:
        """Toàn bộ phân đoạn tri thức đã lập chỉ mục."""
        return self._chunks

    @property
    def chunk_count(self) -> int:
        """Tổng số phân đoạn tri thức trong chỉ mục."""
        return len(self._chunks)

    @property
    def document_count(self) -> int:
        """Tổng số tài liệu gốc đã được nạp."""
        return len({chunk.doc_id for chunk in self._chunks})

    def _index_text(self, chunk: KnowledgeChunk) -> str:
        return " ".join(
            part
            for part in (
                chunk.doc_id,
                chunk.title,
                chunk.section_heading,
                chunk.error_category or "",
                chunk.root_cause_service or "",
                chunk.content,
            )
            if part
        )

    def _build_indices(self) -> None:
        corpus: list[str] = []
        doc_freq: Counter[str] = Counter()

        for chunk in self._chunks:
            text = self._index_text(chunk)
            corpus.append(text)
            tokens = _tokenize(text)
            self._doc_tokens.append(tokens)
            self._doc_tfs.append(Counter(tokens))
            for term in set(tokens):
                doc_freq[term] += 1

        total_docs = len(self._chunks)
        self._avg_doc_len = sum(len(t) for t in self._doc_tokens) / max(1, total_docs)
        self._idf = {
            term: math.log(1.0 + (total_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in doc_freq.items()
        }

        try:
            vectorizer = TfidfVectorizer(
                lowercase=True,
                ngram_range=(1, 2),
                sublinear_tf=True,
                token_pattern=r"(?u)\b\w[\w-]*\b",
            )
            matrix = vectorizer.fit_transform(corpus)
            self._vectorizer = vectorizer
            self._tfidf_matrix = matrix
        except ValueError:
            self._vectorizer = None
            self._tfidf_matrix = None

    def _bm25_scores(self, query_tokens: list[str]) -> list[float]:
        if not query_tokens or not self._chunks:
            return [0.0] * len(self._chunks)

        avg_len = self._avg_doc_len if self._avg_doc_len > 0.0 else 1.0
        scores: list[float] = []
        for tokens, tf_map in zip(self._doc_tokens, self._doc_tfs, strict=True):
            doc_len = len(tokens)
            doc_score = 0.0
            for term in query_tokens:
                tf = tf_map.get(term, 0)
                if tf == 0:
                    continue
                idf = self._idf.get(term, 0.0)
                denom = tf + self._k1 * (1.0 - self._b + self._b * (doc_len / avg_len))
                doc_score += idf * ((tf * (self._k1 + 1.0)) / max(denom, 1e-9))
            scores.append(doc_score)
        return scores

    def retrieve(
        self,
        query: str,
        *,
        error_category: str | None = None,
        root_cause_service: str | None = None,
        runbook_id: str | None = None,
        top_k: int = 4,
        min_score: float = 0.05,
    ) -> list[RetrievedChunk]:
        """Truy hồi top-K phân đoạn tri thức phù hợp nhất theo truy vấn và metadata."""
        if not self._chunks:
            return []

        norm_runbook = runbook_id.strip().upper() if runbook_id else None
        norm_category = (
            error_category.strip().upper()
            if error_category and error_category.strip().upper() != "UNKNOWN"
            else None
        )
        norm_service = root_cause_service.strip() if root_cause_service else None

        query_tokens = _tokenize(query)
        bm25_raw = self._bm25_scores(query_tokens)
        max_bm25 = max(bm25_raw, default=0.0)

        if (
            query.strip()
            and self._vectorizer is not None
            and self._tfidf_matrix is not None
        ):
            q_vec = self._vectorizer.transform([query])
            if q_vec.nnz > 0:
                tfidf_sims = [
                    float(val)
                    for val in cosine_similarity(q_vec, self._tfidf_matrix)[0]
                ]
            else:
                tfidf_sims = [0.0] * len(self._chunks)
        else:
            tfidf_sims = [0.0] * len(self._chunks)

        results: list[RetrievedChunk] = []
        for idx, chunk in enumerate(self._chunks):
            norm_bm25 = (bm25_raw[idx] / max_bm25) if max_bm25 > 0.0 else 0.0
            lexical_score = 0.55 * norm_bm25 + 0.45 * tfidf_sims[idx]

            boost = 0.0
            if norm_runbook and chunk.doc_id == norm_runbook:
                boost += 0.35
            if norm_category and chunk.error_category == norm_category:
                boost += 0.25
            if norm_service and chunk.root_cause_service == norm_service:
                boost += 0.15
            if boost > 0.0:
                heading_lower = chunk.section_heading.lower()
                if any(
                    kw in heading_lower
                    for kw in ("khắc phục", "bước", "triệu chứng")
                ):
                    boost += 0.05

            total_score = round(lexical_score + boost, 4)
            if total_score >= min_score:
                results.append(
                    RetrievedChunk(
                        chunk=chunk,
                        score=total_score,
                        lexical_score=round(lexical_score, 4),
                        metadata_boost=round(boost, 4),
                    )
                )

        results.sort(key=lambda item: (-item.score, item.chunk.chunk_id))
        return results[: max(1, top_k)]

    def retrieve_for_incident(
        self,
        incident: IncidentContext,
        *,
        top_k: int = 4,
    ) -> list[RetrievedChunk]:
        """Truy hồi ngữ cảnh SOP/hướng dẫn cho một `IncidentContext` cụ thể."""
        parts = [
            incident.title,
            incident.error_category or "",
            incident.root_cause_service or "",
            incident.suspected_cause or "",
            *incident.representative_logs[:5],
        ]
        query = " ".join(part.strip() for part in parts if part and part.strip())
        return self.retrieve(
            query,
            error_category=incident.error_category,
            root_cause_service=incident.root_cause_service,
            runbook_id=incident.runbook_id,
            top_k=top_k,
        )
