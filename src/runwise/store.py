"""Keeps the most recent reports in memory for the API. Bounded, so it cannot grow forever."""

from __future__ import annotations

from collections import OrderedDict
from threading import Lock

from runwise.models import TriageReport


class ReportStore:
    def __init__(self, capacity: int = 200) -> None:
        self._capacity = max(1, capacity)
        self._reports: OrderedDict[str, TriageReport] = OrderedDict()
        self._lock = Lock()

    def add(self, report: TriageReport) -> None:
        with self._lock:
            self._reports[report.id] = report
            self._reports.move_to_end(report.id)
            while len(self._reports) > self._capacity:
                self._reports.popitem(last=False)

    def get(self, report_id: str) -> TriageReport | None:
        with self._lock:
            return self._reports.get(report_id)

    def recent(self, limit: int = 20) -> list[TriageReport]:
        with self._lock:
            return list(reversed(self._reports.values()))[:limit]

    def __len__(self) -> int:
        with self._lock:
            return len(self._reports)
