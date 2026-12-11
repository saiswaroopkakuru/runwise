"""The triage pipeline: dedup -> gather context -> match runbooks -> summarize -> deliver.

Every stage is timed, every failure degrades instead of dropping the alert:
no cluster access still yields a report from the alert alone, and an LLM
failure falls back to the rule-based summarizer.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from runwise import metrics
from runwise.context.base import ContextProvider
from runwise.dedup import TTLDeduper
from runwise.llm.base import LLMError, LLMProvider, TriageInput
from runwise.llm.mock import RuleBasedSummarizer
from runwise.models import Alert, AlertmanagerWebhook, AlertStatus, ClusterContext, TriageReport
from runwise.notify.base import Notifier
from runwise.runbooks import RunbookIndex
from runwise.store import ReportStore

log = logging.getLogger(__name__)


@contextmanager
def _stage(name: str) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        metrics.STAGE_DURATION.labels(stage=name).observe(time.perf_counter() - start)


class TriageEngine:
    def __init__(
        self,
        context_provider: ContextProvider,
        llm: LLMProvider,
        runbooks: RunbookIndex,
        store: ReportStore,
        notifiers: Sequence[Notifier] = (),
        deduper: TTLDeduper | None = None,
        max_concurrent: int = 4,
        max_pending: int = 100,
        llm_timeout_seconds: float = 45.0,
        triage_resolved: bool = False,
    ) -> None:
        self.context_provider = context_provider
        self.llm = llm
        self.runbooks = runbooks
        self.store = store
        self.notifiers = list(notifiers)
        # `is not None`, not `or`: an empty deduper has len 0 and would read as falsy.
        self.deduper = deduper if deduper is not None else TTLDeduper(0)
        self._fallback = RuleBasedSummarizer()
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._max_pending = max_pending
        self._llm_timeout = llm_timeout_seconds
        self._triage_resolved = triage_resolved
        self._tasks: set[asyncio.Task[TriageReport | None]] = set()
        metrics.RUNBOOKS_LOADED.set(len(runbooks))

    @property
    def pending(self) -> int:
        return len(self._tasks)

    def accept(self, webhook: AlertmanagerWebhook) -> list[str]:
        """Schedule triage for each alert worth triaging. Returns the fingerprints accepted.

        Runs synchronously so the webhook can answer Alertmanager immediately; the
        work happens in background tasks bounded by a semaphore.
        """
        accepted: list[str] = []
        for alert in webhook.alerts:
            metrics.ALERTS_RECEIVED.labels(status=alert.status.value).inc()
            key = alert.stable_fingerprint()
            if alert.status is AlertStatus.RESOLVED:
                self.deduper.forget(key)  # a re-fire after resolution deserves fresh triage
                if not self._triage_resolved:
                    metrics.ALERTS_SKIPPED.labels(reason="resolved").inc()
                    continue
            if self.pending >= self._max_pending:
                metrics.ALERTS_SKIPPED.labels(reason="queue_full").inc()
                log.warning("triage queue full (%d); dropping %s", self.pending, alert.name)
                continue
            if alert.status is AlertStatus.FIRING and not self.deduper.should_process(key):
                metrics.ALERTS_SKIPPED.labels(reason="duplicate").inc()
                continue
            task = asyncio.get_running_loop().create_task(self._run(alert))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            accepted.append(key)
        return accepted

    async def drain(self, wait_seconds: float | None = None) -> None:
        """Wait for in-flight triage (used on shutdown and in tests)."""
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=wait_seconds)

    async def _run(self, alert: Alert) -> TriageReport | None:
        async with self._semaphore:
            try:
                return await self.triage(alert)
            except Exception:  # the pipeline must never take the service down
                metrics.TRIAGE_TOTAL.labels(outcome="error").inc()
                log.exception("triage failed for %s", alert.name)
                return None

    async def triage(self, alert: Alert) -> TriageReport:
        start = time.perf_counter()
        metrics.IN_FLIGHT.inc()
        try:
            with _stage("context"):
                try:
                    context = await self.context_provider.gather(alert)
                except Exception as exc:
                    metrics.CONTEXT_ERRORS.labels(source="provider").inc()
                    log.warning("context provider failed: %s", exc)
                    context = ClusterContext(
                        namespace=alert.namespace, errors=[f"context provider failed: {exc}"]
                    )

            with _stage("runbooks"):
                matched = self.runbooks.match(alert)

            inp = TriageInput(alert=alert, context=context, runbooks=matched)
            provider_name = self.llm.name
            fallback_used = False
            with _stage("summarize"):
                try:
                    summary = await asyncio.wait_for(self.llm.summarize(inp), self._llm_timeout)
                    metrics.LLM_REQUESTS.labels(provider=provider_name, outcome="ok").inc()
                except (LLMError, TimeoutError) as exc:
                    outcome = exc.outcome if isinstance(exc, LLMError) else "timeout"
                    metrics.LLM_REQUESTS.labels(provider=provider_name, outcome=outcome).inc()
                    metrics.LLM_FALLBACKS.inc()
                    log.warning("LLM %s failed (%s); using rule-based fallback", provider_name, exc)
                    summary = self._fallback.summarize_sync(inp)
                    fallback_used = True

            duration = time.perf_counter() - start
            report = TriageReport(
                id=uuid.uuid4().hex[:12],
                alert_name=alert.name,
                fingerprint=alert.stable_fingerprint(),
                status=alert.status,
                severity=alert.severity,
                namespace=alert.namespace,
                labels=dict(alert.labels),
                summary=summary,
                runbooks=[self.runbooks.ref(rb, alert) for rb in matched],
                context=context,
                provider=provider_name,
                fallback_used=fallback_used,
                duration_ms=round(duration * 1000, 1),
            )
            self.store.add(report)

            with _stage("deliver"):
                await self._deliver(report)

            outcome = "degraded" if fallback_used or context.errors else "success"
            metrics.TRIAGE_TOTAL.labels(outcome=outcome).inc()
            metrics.TRIAGE_DURATION.observe(time.perf_counter() - start)
            return report
        finally:
            metrics.IN_FLIGHT.dec()

    async def _deliver(self, report: TriageReport) -> None:
        results = await asyncio.gather(
            *(n.send(report) for n in self.notifiers), return_exceptions=True
        )
        for notifier, result in zip(self.notifiers, results, strict=True):
            if isinstance(result, BaseException):
                log.error("notifier %s failed for %s: %s", notifier.name, report.id, result)
