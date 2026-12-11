from __future__ import annotations

import logging
from typing import Protocol

from runwise.models import TriageReport

log = logging.getLogger("runwise.report")


class Notifier(Protocol):
    name: str

    async def send(self, report: TriageReport) -> None: ...


class LogNotifier:
    """Writes one structured log line per report, so reports land in Splunk/Loki for free."""

    name = "log"

    async def send(self, report: TriageReport) -> None:
        log.info(
            "triage report %s: %s",
            report.id,
            report.summary.headline,
            extra={
                "report_id": report.id,
                "alert": report.alert_name,
                "confidence": report.summary.confidence,
                "provider": report.provider,
                "fallback_used": report.fallback_used,
            },
        )
