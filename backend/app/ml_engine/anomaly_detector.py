"""Phân hệ 2: Phát hiện bất thường lai (Thống kê thích nghi + Isolation Forest thuần CPU)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.ml_engine.feature_extractor import FEATURE_NAMES, ServiceWindowFeatures


@dataclass(frozen=True)
class DetectorConfig:
    """Tham số ngưỡng phát hiện bất thường và cấu hình Isolation Forest."""

    error_rate_threshold: float = 0.2
    warn_rate_threshold: float = 0.4
    latency_p95_threshold_ms: float = 1000.0
    zscore_threshold: float = 3.0
    min_error_rate_for_zscore: float = 0.05
    min_error_count_for_zscore: int = 2
    anomaly_score_threshold: float = 0.55
    contamination: float = 0.01
    n_estimators: int = 150
    random_state: int = 42


@dataclass(frozen=True)
class AnomalyEvent:
    """Sự kiện bất thường phát hiện trên một cửa sổ thời gian của một dịch vụ."""

    service: str
    window_start: datetime
    window_end: datetime
    anomaly_score: float
    is_anomaly: bool
    detector_mode: str
    reasons: tuple[str, ...]
    features: ServiceWindowFeatures


class HybridAnomalyDetector:
    """Bộ phát hiện bất thường 2 lớp: chống cold-start bằng thống kê và Isolation Forest."""

    def __init__(self, config: DetectorConfig | None = None) -> None:
        self.config = config or DetectorConfig()
        self._pipeline: Pipeline | None = None
        self._baseline_mean: np.ndarray | None = None
        self._baseline_std: np.ndarray | None = None

    @property
    def is_fitted(self) -> bool:
        """Cho biết mô hình Isolation Forest đã được huấn luyện hoặc nạp cục bộ chưa."""
        return self._pipeline is not None

    def fit(self, normal_windows: Sequence[ServiceWindowFeatures]) -> HybridAnomalyDetector:
        """Huấn luyện chuẩn hóa và Isolation Forest trên các cửa sổ vận hành bình thường."""
        if len(normal_windows) < 5:
            raise ValueError("Cần tối thiểu 5 cửa sổ bình thường để huấn luyện Isolation Forest.")

        matrix = np.asarray([win.to_vector() for win in normal_windows], dtype=float)
        self._baseline_mean = np.mean(matrix, axis=0)
        min_stds = np.array([1.0, 0.5, 0.5, 0.05, 0.5, 0.1, 10.0], dtype=float)
        self._baseline_std = np.maximum(np.std(matrix, axis=0), min_stds)

        pipeline = Pipeline(
            steps=[
                ("scaler", StandardScaler()),
                (
                    "iforest",
                    IsolationForest(
                        n_estimators=self.config.n_estimators,
                        contamination=self.config.contamination,
                        random_state=self.config.random_state,
                    ),
                ),
            ]
        )
        pipeline.fit(matrix)
        self._pipeline = pipeline
        return self

    def _statistical_assessment(self, window: ServiceWindowFeatures) -> tuple[float, list[str]]:
        cfg = self.config
        score = 0.0
        reasons: list[str] = []

        if window.error_count >= 1 and window.error_rate >= cfg.error_rate_threshold:
            score = max(score, min(1.0, 0.55 + 0.45 * window.error_rate))
            reasons.append("error_rate_spike")

        if window.warn_count >= 1 and window.warn_rate >= cfg.warn_rate_threshold:
            score = max(score, min(0.95, 0.55 + 0.35 * window.warn_rate))
            reasons.append("warn_rate_spike")

        if window.p95_latency_ms >= cfg.latency_p95_threshold_ms:
            latency_ratio = min(
                1.0, (window.p95_latency_ms - cfg.latency_p95_threshold_ms) / 4000.0
            )
            score = max(score, min(0.95, 0.55 + 0.40 * latency_ratio))
            reasons.append("latency_p95_spike")

        if self._baseline_mean is not None and self._baseline_std is not None:
            vec = window.to_vector()
            z_err = (vec[3] - float(self._baseline_mean[3])) / float(self._baseline_std[3])
            z_lat = (vec[6] - float(self._baseline_mean[6])) / float(self._baseline_std[6])
            err_z_hit = (
                z_err >= cfg.zscore_threshold
                and window.error_rate >= cfg.min_error_rate_for_zscore
                and window.error_count >= cfg.min_error_count_for_zscore
            )
            lat_z_hit = (
                z_lat >= cfg.zscore_threshold
                and window.p95_latency_ms > max(200.0, float(self._baseline_mean[6]) * 3.0)
            )
            if err_z_hit or lat_z_hit:
                triggered_z = max(
                    z_err if err_z_hit else 0.0,
                    z_lat if lat_z_hit else 0.0,
                )
                z_score = min(0.95, 0.55 + 0.08 * min(5.0, triggered_z - cfg.zscore_threshold))
                score = max(score, z_score)
                reasons.append("adaptive_zscore_spike")

        return score, reasons

    def _iforest_score(self, window: ServiceWindowFeatures) -> float:
        if self._pipeline is None:
            return 0.0
        decision = float(self._pipeline.decision_function([window.to_vector()])[0])
        exponent = max(-30.0, min(30.0, 6.0 * decision))
        return 1.0 / (1.0 + math.exp(exponent))

    def _is_healthy_high_load_window(self, window: ServiceWindowFeatures) -> bool:
        """Kiểm tra cửa sổ chỉ tăng lưu lượng INFO hợp lệ để tránh báo động giả theo tải."""
        if window.error_count != 0 or window.warn_count != 0:
            return False
        if window.p95_latency_ms >= self.config.latency_p95_threshold_ms:
            return False
        if self._baseline_mean is not None:
            max_healthy_lat = max(200.0, float(self._baseline_mean[6]) * 3.0)
            max_healthy_tpls = max(3, int(float(self._baseline_mean[4]) * 2.0 + 1))
            if window.p95_latency_ms > max_healthy_lat:
                return False
            if window.unique_templates > max_healthy_tpls:
                return False
        return True

    def score_window(self, window: ServiceWindowFeatures) -> AnomalyEvent:
        """Chấm điểm bất thường cho một cửa sổ dịch vụ."""
        stat_score, reasons = self._statistical_assessment(window)

        if not self.is_fitted:
            final_score = round(stat_score, 4)
            mode = "statistical"
        else:
            ml_score = self._iforest_score(window)
            mode = "hybrid"
            if stat_score == 0.0 and self._is_healthy_high_load_window(window):
                capped = max(0.0, self.config.anomaly_score_threshold - 0.10)
                final_score = min(ml_score * 0.45, capped)
            else:
                if ml_score >= 0.65:
                    reasons.append("isolation_forest_outlier")
                if stat_score > 0.0:
                    final_score = max(stat_score, ml_score)
                else:
                    final_score = ml_score * 0.75
            final_score = round(min(1.0, max(0.0, final_score)), 4)

        is_anomaly = final_score >= self.config.anomaly_score_threshold
        return AnomalyEvent(
            service=window.service,
            window_start=window.window_start,
            window_end=window.window_end,
            anomaly_score=final_score,
            is_anomaly=is_anomaly,
            detector_mode=mode,
            reasons=tuple(reasons),
            features=window,
        )

    def detect(self, windows: Sequence[ServiceWindowFeatures]) -> list[AnomalyEvent]:
        """Chấm điểm bất thường cho toàn bộ danh sách cửa sổ."""
        return [self.score_window(window) for window in windows]

    def save(self, model_path: Path) -> None:
        """Lưu mô hình Isolation Forest và thống kê nền ra tệp cục bộ."""
        model_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pipeline": self._pipeline,
            "baseline_mean": self._baseline_mean,
            "baseline_std": self._baseline_std,
            "config": self.config,
            "feature_names": FEATURE_NAMES,
        }
        joblib.dump(payload, model_path)

    @classmethod
    def load(cls, model_path: Path) -> HybridAnomalyDetector:
        """Nạp trọng số mô hình cục bộ ở chế độ 100% Offline."""
        payload = joblib.load(model_path)
        detector = cls(config=payload["config"])
        detector._pipeline = payload["pipeline"]
        detector._baseline_mean = payload["baseline_mean"]
        detector._baseline_std = payload["baseline_std"]
        return detector
