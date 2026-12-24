"""Phân hệ 2: Tương quan chuỗi sự kiện bất thường đa dịch vụ theo cửa sổ thời gian."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from app.ml_engine.anomaly_detector import AnomalyEvent


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class CorrelatedCluster:
    """Cụm các sự kiện bất thường đa dịch vụ có liên hệ nhân quả theo thời gian."""

    cluster_index: int
    window_start: datetime
    window_end: datetime
    anomalous_services: tuple[str, ...]
    service_first_seen: dict[str, datetime]
    service_peak_scores: dict[str, float]
    max_anomaly_score: float
    shared_trace_ids: tuple[str, ...]
    all_trace_ids: tuple[str, ...]
    template_ids: tuple[str, ...]
    events: tuple[AnomalyEvent, ...]


class TemporalEventCorrelator:
    """Gom cụm sự kiện bất thường xảy ra gần nhau hoặc dùng chung trace_id."""

    def __init__(self, *, correlation_window_seconds: int = 120) -> None:
        self.correlation_window_seconds = max(1, correlation_window_seconds)

    def correlate(
        self,
        events: Sequence[AnomalyEvent],
        *,
        only_anomalies: bool = True,
    ) -> list[CorrelatedCluster]:
        """Liên kết các AnomalyEvent thành từng cụm sự cố theo cửa sổ thời gian."""
        selected = [ev for ev in events if ev.is_anomaly] if only_anomalies else list(events)
        if not selected:
            return []

        ordered = sorted(
            selected,
            key=lambda ev: (
                _as_utc(ev.window_start),
                _as_utc(ev.features.first_error_at or ev.window_start),
                ev.service,
            ),
        )

        groups: list[list[AnomalyEvent]] = []
        current_group: list[AnomalyEvent] = [ordered[0]]
        cluster_end = ordered[0].window_end
        cluster_traces: set[str] = set(ordered[0].features.trace_ids)

        for ev in ordered[1:]:
            gap_sec = (_as_utc(ev.window_start) - _as_utc(cluster_end)).total_seconds()
            ev_traces = set(ev.features.trace_ids)
            shares_trace = bool(cluster_traces & ev_traces)

            within_gap = gap_sec <= self.correlation_window_seconds
            within_trace_gap = shares_trace and gap_sec <= 2 * self.correlation_window_seconds

            if within_gap or within_trace_gap:
                current_group.append(ev)
                if _as_utc(ev.window_end) > _as_utc(cluster_end):
                    cluster_end = ev.window_end
                cluster_traces.update(ev_traces)
            else:
                groups.append(current_group)
                current_group = [ev]
                cluster_end = ev.window_end
                cluster_traces = set(ev_traces)

        groups.append(current_group)

        clusters: list[CorrelatedCluster] = []
        for idx, grp in enumerate(groups, start=1):
            win_start = min((ev.window_start for ev in grp), key=_as_utc)
            win_end = max((ev.window_end for ev in grp), key=_as_utc)

            service_first_seen: dict[str, datetime] = {}
            service_peak_scores: dict[str, float] = {}
            trace_services: dict[str, set[str]] = defaultdict(set)
            all_traces: set[str] = set()
            all_templates: set[str] = set()

            for ev in grp:
                ev_first = ev.features.first_error_at or ev.window_start
                prev_first = service_first_seen.get(ev.service)
                if prev_first is None or _as_utc(ev_first) < _as_utc(prev_first):
                    service_first_seen[ev.service] = ev_first

                prev_peak = service_peak_scores.get(ev.service, 0.0)
                if ev.anomaly_score > prev_peak:
                    service_peak_scores[ev.service] = ev.anomaly_score

                for tr in ev.features.trace_ids:
                    trace_services[tr].add(ev.service)
                    all_traces.add(tr)

                all_templates.update(ev.features.template_ids)

            shared_traces = tuple(
                sorted(tr for tr, svcs in trace_services.items() if len(svcs) >= 2)
            )
            max_score = max(ev.anomaly_score for ev in grp)

            clusters.append(
                CorrelatedCluster(
                    cluster_index=idx,
                    window_start=win_start,
                    window_end=win_end,
                    anomalous_services=tuple(sorted(service_first_seen.keys())),
                    service_first_seen=service_first_seen,
                    service_peak_scores=service_peak_scores,
                    max_anomaly_score=max_score,
                    shared_trace_ids=shared_traces,
                    all_trace_ids=tuple(sorted(all_traces)),
                    template_ids=tuple(sorted(all_templates)),
                    events=tuple(grp),
                )
            )

        return clusters
