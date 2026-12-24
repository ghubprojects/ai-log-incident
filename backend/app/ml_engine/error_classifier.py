"""Phân hệ 2: Phân loại nhóm lỗi kỹ thuật (LightGBM + Tập luật đặc trưng mẫu)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import joblib
from lightgbm import LGBMClassifier
from sklearn.feature_extraction.text import TfidfVectorizer


class ErrorCategory(StrEnum):
    """Danh mục nhóm lỗi kỹ thuật chuẩn theo từ điển thuật ngữ."""

    DB_POOL_EXHAUSTION = "DB_POOL_EXHAUSTION"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    AUTH_FAILURE = "AUTH_FAILURE"
    RESOURCE_SATURATION = "RESOURCE_SATURATION"
    NETWORK_ERROR = "NETWORK_ERROR"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ErrorClassification:
    """Kết quả phân loại nhóm lỗi kỹ thuật và độ tin cậy."""

    error_category: ErrorCategory
    confidence: float
    classifier_mode: str
    matched_signals: tuple[str, ...]
    scores: dict[str, float]


_CATEGORY_RULES: dict[ErrorCategory, tuple[tuple[str, float], ...]] = {
    ErrorCategory.DB_POOL_EXHAUSTION: (
        ("remaining connection slots", 3.5),
        ("pooltimeoutexception", 3.5),
        ("connection pool exhausted", 3.5),
        ("failed acquiring db connection", 3.0),
        ("wait_lock_ms", 2.0),
        ("deadlock", 2.5),
        ("lock contention", 2.5),
    ),
    ErrorCategory.AUTH_FAILURE: (
        ("signatureverificationerror", 3.5),
        ("certificate keystore", 3.5),
        ("keystore expired", 3.5),
        ("verify_failed", 2.5),
        ("http 502", 1.5),
        ("unauthorized", 2.0),
        ("invalid token", 2.5),
        ("http 401", 2.0),
        ("http 403", 2.0),
    ),
    ErrorCategory.RESOURCE_SATURATION: (
        ("oom command not allowed", 3.5),
        ("maxmemory", 3.0),
        ("evicted_keys", 2.5),
        ("redistimeouterror", 2.5),
        ("cachefallbackwarning", 2.5),
        ("out of memory", 3.0),
        ("outofmemory", 3.0),
        ("disk full", 2.5),
    ),
    ErrorCategory.UPSTREAM_TIMEOUT: (
        ("workerpoolstarvederror", 3.5),
        ("exceeded deadline", 3.0),
        ("gateway timeout", 1.5),
        ("http 504", 1.5),
        ("slowupstreamwarning", 1.5),
        ("cpu_pct", 2.0),
        ("read timed out", 2.0),
    ),
    ErrorCategory.NETWORK_ERROR: (
        ("connection refused", 3.0),
        ("connection reset", 3.0),
        ("broken pipe", 2.5),
        ("dns lookup failed", 3.0),
        ("network unreachable", 3.0),
        ("no route to host", 3.0),
        ("socket timeout", 2.0),
    ),
}


def _read_log_item(item: Any) -> tuple[str, str, str]:
    if isinstance(item, Mapping):
        level = str(item.get("level", "INFO")).strip().upper()
        service = str(item.get("service", "")).strip()
        text = str(
            item.get("template_pattern")
            or item.get("sanitized_message")
            or item.get("raw_message")
            or ""
        ).strip()
        return level, service, text

    level = str(getattr(item, "level", "INFO")).strip().upper()
    service = str(getattr(item, "service", "")).strip()
    text = str(
        getattr(item, "template_pattern", "")
        or getattr(item, "sanitized_message", "")
        or ""
    ).strip()
    return level, service, text


class ErrorClassifier:
    """Bộ phân loại nhóm lỗi kết hợp tập luật đặc trưng mẫu và LightGBM thuần CPU."""

    def __init__(self, *, random_state: int = 42, min_confidence: float = 0.45) -> None:
        self._random_state = random_state
        self._min_confidence = min_confidence
        self._vectorizer: TfidfVectorizer | None = None
        self._model: LGBMClassifier | None = None
        self._classes: tuple[str, ...] = ()

    @property
    def is_fitted(self) -> bool:
        """Cho biết mô hình LightGBM đã được huấn luyện hoặc nạp cục bộ chưa."""
        return self._vectorizer is not None and self._model is not None and bool(self._classes)

    def fit(
        self,
        texts: Sequence[str],
        labels: Sequence[str | ErrorCategory],
    ) -> ErrorClassifier:
        """Huấn luyện TF-IDF và LightGBM từ tập mẫu nhật ký đã gán nhãn."""
        if len(texts) != len(labels):
            raise ValueError("Số lượng văn bản và nhãn huấn luyện phải bằng nhau.")
        if len(texts) < 10:
            raise ValueError("Cần tối thiểu 10 mẫu để huấn luyện ErrorClassifier.")

        norm_labels = [
            lbl.value if isinstance(lbl, ErrorCategory) else str(lbl).strip().upper()
            for lbl in labels
        ]
        classes = tuple(sorted(set(norm_labels)))
        if len(classes) < 2:
            raise ValueError("Cần tối thiểu 2 nhóm lỗi khác nhau để huấn luyện phân loại.")

        label_to_idx = {name: idx for idx, name in enumerate(classes)}
        y = [label_to_idx[lbl] for lbl in norm_labels]

        vectorizer = TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),
            max_features=256,
            sublinear_tf=True,
        )
        matrix = vectorizer.fit_transform(texts)

        model = LGBMClassifier(
            n_estimators=60,
            learning_rate=0.1,
            num_leaves=15,
            min_child_samples=3,
            random_state=self._random_state,
            verbosity=-1,
        )
        model.fit(matrix, y)

        self._vectorizer = vectorizer
        self._model = model
        self._classes = classes
        return self

    def _rule_assess(self, text: str) -> tuple[dict[str, float], dict[str, list[str]]]:
        lowered = text.lower()
        raw_scores: dict[str, float] = {}
        matched_signals: dict[str, list[str]] = {}

        for category, rules in _CATEGORY_RULES.items():
            total_weight = 0.0
            hits: list[str] = []
            for keyword, weight in rules:
                if keyword in lowered:
                    total_weight += weight
                    hits.append(keyword)
            if total_weight > 0.0:
                raw_scores[category.value] = total_weight
                matched_signals[category.value] = hits

        return raw_scores, matched_signals

    def classify_text(self, text: str, *, service: str | None = None) -> ErrorClassification:
        """Phân loại một đoạn thông điệp nhật ký hoặc văn bản tổng hợp cụm lỗi."""
        enriched = f"{service.strip()} {text.strip()}".strip() if service else text.strip()
        raw_scores, signals = self._rule_assess(enriched)

        if self.is_fitted and self._vectorizer is not None and self._model is not None:
            features = self._vectorizer.transform([enriched])
            if features.nnz > 0:
                probs = self._model.predict_proba(features)[0]
                scores = {
                    cls_name: round(float(prob), 4)
                    for cls_name, prob in zip(self._classes, probs, strict=True)
                }
                best_label = max(self._classes, key=lambda name: (scores[name], name))
                best_prob = scores[best_label]
                if best_prob >= self._min_confidence:
                    return ErrorClassification(
                        error_category=ErrorCategory(best_label),
                        confidence=round(best_prob, 4),
                        classifier_mode="lightgbm",
                        matched_signals=tuple(signals.get(best_label, [])),
                        scores=scores,
                    )

        total = sum(raw_scores.values())
        if total <= 0.0:
            return ErrorClassification(
                error_category=ErrorCategory.UNKNOWN,
                confidence=0.0,
                classifier_mode="rule_based",
                matched_signals=(),
                scores={},
            )

        scores = {key: round(val / total, 4) for key, val in raw_scores.items()}
        best_label = min(raw_scores.keys(), key=lambda name: (-raw_scores[name], name))
        best_raw = raw_scores[best_label]
        confidence = round(min(0.99, 0.5 + 0.5 * (best_raw / total)), 4)

        return ErrorClassification(
            error_category=ErrorCategory(best_label),
            confidence=confidence,
            classifier_mode="rule_based",
            matched_signals=tuple(signals.get(best_label, [])),
            scores=scores,
        )

    def classify_logs(self, logs: Iterable[Any]) -> ErrorClassification:
        """Phân loại nhóm lỗi từ tập bản ghi nhật ký, ưu tiên mức ERROR/CRITICAL/WARN."""
        priority_chunks: list[str] = []
        fallback_chunks: list[str] = []

        for item in logs:
            level, service, text = _read_log_item(item)
            if not text:
                continue
            chunk = f"{service} {text}".strip() if service else text
            fallback_chunks.append(chunk)
            if level in {"ERROR", "CRITICAL", "WARN"}:
                priority_chunks.append(chunk)

        selected = priority_chunks if priority_chunks else fallback_chunks
        if not selected:
            return ErrorClassification(
                error_category=ErrorCategory.UNKNOWN,
                confidence=0.0,
                classifier_mode="lightgbm" if self.is_fitted else "rule_based",
                matched_signals=(),
                scores={},
            )

        deduped = list(dict.fromkeys(selected))
        combined_text = " ".join(deduped)
        return self.classify_text(combined_text)

    def save(self, model_path: Path) -> None:
        """Lưu bộ vector hóa TF-IDF và mô hình LightGBM ra tệp cục bộ."""
        model_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "vectorizer": self._vectorizer,
            "model": self._model,
            "classes": self._classes,
            "random_state": self._random_state,
            "min_confidence": self._min_confidence,
        }
        joblib.dump(payload, model_path)

    @classmethod
    def load(cls, model_path: Path) -> ErrorClassifier:
        """Nạp trọng số mô hình phân loại cục bộ ở chế độ 100% Offline."""
        payload = joblib.load(model_path)
        classifier = cls(
            random_state=int(payload.get("random_state", 42)),
            min_confidence=float(payload.get("min_confidence", 0.45)),
        )
        classifier._vectorizer = payload["vectorizer"]
        classifier._model = payload["model"]
        classifier._classes = tuple(payload["classes"])
        return classifier
