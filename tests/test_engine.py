import asyncio
from collections.abc import Awaitable, Callable

import pytest

from runwise import metrics
from runwise.context.base import NullContextProvider
from runwise.dedup import TTLDeduper
from runwise.engine import TriageEngine
from runwise.llm.base import LLMError, TriageInput
from runwise.models import (
    Alert,
    AlertmanagerWebhook,
    AlertStatus,
    ClusterContext,
    TriageReport,
    TriageSummary,
)
from runwise.runbooks import RunbookIndex
from runwise.store import ReportStore

SUMMARY = TriageSummary(
    headline="h",
    probable_cause="c",
    confidence="high",
    evidence=["e"],
    next_steps=["s"],
    escalate=False,
)


class FakeLLM:
    name = "fake"

    def __init__(self, behaviour: Callable[[], Awaitable[TriageSummary]]) -> None:
        self.behaviour = behaviour
        self.calls = 0

    async def summarize(self, inp: TriageInput) -> TriageSummary:
        self.calls += 1
        return await self.behaviour()


async def ok() -> TriageSummary:
    return SUMMARY


async def fail() -> TriageSummary:
    raise LLMError("boom", outcome="refused")


async def hang() -> TriageSummary:
    await asyncio.sleep(10)
    return SUMMARY


class BrokenContext:
    name = "broken"

    async def gather(self, alert: Alert) -> ClusterContext:
        raise ConnectionError("api server unreachable")


class RecordingNotifier:
    name = "recorder"

    def __init__(self, fail: bool = False) -> None:
        self.reports: list[TriageReport] = []
        self.fail = fail

    async def send(self, report: TriageReport) -> None:
        if self.fail:
            raise RuntimeError("slack down")
        self.reports.append(report)


def make_engine(runbook_index: RunbookIndex, llm: FakeLLM, **kwargs: object) -> TriageEngine:
    params: dict[str, object] = {
        "context_provider": NullContextProvider(),
        "llm": llm,
        "runbooks": runbook_index,
        "store": ReportStore(10),
        **kwargs,
    }
    return TriageEngine(**params)  # type: ignore[arg-type]


def test_happy_path(runbook_index: RunbookIndex, crashloop_alert: Alert) -> None:
    engine = make_engine(runbook_index, FakeLLM(ok))
    report = asyncio.run(engine.triage(crashloop_alert))
    assert report.summary == SUMMARY
    assert report.provider == "fake"
    assert not report.fallback_used
    assert report.runbooks[0].id == "pod-crashlooping"
    assert engine.store.get(report.id) == report


@pytest.mark.parametrize("behaviour", [fail, hang])
def test_llm_failure_falls_back(
    runbook_index: RunbookIndex,
    crashloop_alert: Alert,
    behaviour: Callable[[], Awaitable[TriageSummary]],
) -> None:
    before = metrics.LLM_FALLBACKS._value.get()
    engine = make_engine(runbook_index, FakeLLM(behaviour), llm_timeout_seconds=0.05)
    report = asyncio.run(engine.triage(crashloop_alert))
    assert report.fallback_used
    assert report.summary.next_steps  # rule-based steps from the runbook
    assert metrics.LLM_FALLBACKS._value.get() == before + 1


def test_context_failure_degrades(runbook_index: RunbookIndex, crashloop_alert: Alert) -> None:
    engine = make_engine(runbook_index, FakeLLM(ok), context_provider=BrokenContext())
    report = asyncio.run(engine.triage(crashloop_alert))
    assert "api server unreachable" in report.context.errors[0]


def test_notifier_failure_does_not_lose_report(
    runbook_index: RunbookIndex, crashloop_alert: Alert
) -> None:
    good, bad = RecordingNotifier(), RecordingNotifier(fail=True)
    engine = make_engine(runbook_index, FakeLLM(ok), notifiers=[bad, good])
    report = asyncio.run(engine.triage(crashloop_alert))
    assert good.reports == [report]
    assert len(engine.store) == 1


def test_accept_dedups_and_skips_resolved(
    runbook_index: RunbookIndex, crashloop_webhook: AlertmanagerWebhook
) -> None:
    llm = FakeLLM(ok)

    async def scenario() -> tuple[list[str], list[str], list[str], list[str]]:
        engine = make_engine(runbook_index, llm, deduper=TTLDeduper(600))
        first = engine.accept(crashloop_webhook)
        second = engine.accept(crashloop_webhook)  # Alertmanager resend
        resolved = crashloop_webhook.model_copy(deep=True)
        resolved.alerts[0].status = AlertStatus.RESOLVED
        third = engine.accept(resolved)
        fourth = engine.accept(crashloop_webhook)  # re-fire after resolve
        await engine.drain()
        return first, second, third, fourth

    first, second, third, fourth = asyncio.run(scenario())
    assert len(first) == 1
    assert second == [] and third == []
    assert fourth == first
    assert llm.calls == 2


def test_queue_limit(runbook_index: RunbookIndex, crashloop_webhook: AlertmanagerWebhook) -> None:
    async def scenario() -> int:
        engine = make_engine(runbook_index, FakeLLM(hang), max_pending=1, llm_timeout_seconds=0.05)
        hook = crashloop_webhook.model_copy(deep=True)
        second = hook.alerts[0].model_copy(update={"fingerprint": "other"})
        hook.alerts.append(second)
        accepted = engine.accept(hook)
        await engine.drain()
        return len(accepted)

    assert asyncio.run(scenario()) == 1
