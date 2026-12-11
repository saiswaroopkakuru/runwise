import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from runwise.context.static import StaticContextProvider
from runwise.llm.base import TriageInput
from runwise.llm.mock import RuleBasedSummarizer
from runwise.llm.prompt import SUMMARY_SCHEMA, build_user_prompt
from runwise.models import Alert, ClusterContext, PodSnapshot, RolloutInfo
from runwise.runbooks import RunbookIndex
from tests.conftest import EXAMPLES, make_alert

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)


def _ctx(**kwargs: object) -> ClusterContext:
    return ClusterContext.model_validate({"namespace": "demo", **kwargs})


def test_oomkilled_is_high_confidence() -> None:
    ctx = _ctx(
        pods=[
            PodSnapshot(
                name="api-1",
                phase="Running",
                ready=True,
                restarts=3,
                last_termination_reason="OOMKilled",
                last_exit_code=137,
            )
        ]
    )
    s = RuleBasedSummarizer(now=NOW).summarize_sync(
        TriageInput(make_alert(alertname="ContainerOOMKilled", namespace="demo"), ctx)
    )
    assert s.confidence == "high"
    assert "OOMKilled" in s.probable_cause
    assert any("exit 137" in e for e in s.evidence)


def test_recent_rollout_is_named_as_trigger() -> None:
    ctx = _ctx(
        rollout=RolloutInfo(
            workload="deployment/api",
            revision="9",
            image="api:2.0",
            changed_at=NOW - timedelta(minutes=7),
        )
    )
    s = RuleBasedSummarizer(now=NOW).summarize_sync(TriageInput(make_alert(), ctx))
    assert "7 minutes ago" in s.probable_cause
    assert s.confidence == "medium"


def test_old_rollout_is_not_blamed() -> None:
    ctx = _ctx(rollout=RolloutInfo(workload="deployment/api", changed_at=NOW - timedelta(days=3)))
    s = RuleBasedSummarizer(now=NOW).summarize_sync(TriageInput(make_alert(), ctx))
    assert s.confidence == "low"


def test_next_steps_come_from_runbook_checks(
    runbook_index: RunbookIndex, crashloop_alert: Alert
) -> None:
    rbs = runbook_index.match(crashloop_alert)
    s = RuleBasedSummarizer(now=NOW).summarize_sync(TriageInput(crashloop_alert, _ctx(), rbs))
    assert any("--previous" in step for step in s.next_steps)
    assert "kubectl -n shop logs checkout-7d9f8b6c5-x2k4q --previous" in " ".join(s.next_steps)
    assert "$NAMESPACE" not in " ".join(s.next_steps)


def test_no_evidence_gives_generic_steps_and_escalation() -> None:
    alert = make_alert(alertname="Mystery", severity="critical", namespace="ns", pod="p")
    s = RuleBasedSummarizer(now=NOW).summarize_sync(TriageInput(alert, ClusterContext()))
    assert s.confidence == "low"
    assert s.escalate is True
    assert s.next_steps[0].startswith("kubectl -n ns get pods")


def test_log_errors_become_evidence(crashloop_alert: Alert) -> None:
    provider = StaticContextProvider.from_file(EXAMPLES / "static-context.json")
    ctx = asyncio.run(provider.gather(crashloop_alert))
    s = RuleBasedSummarizer(now=NOW).summarize_sync(TriageInput(crashloop_alert, ctx))
    assert any("PAYMENTS_API_URL" in e for e in s.evidence)
    assert "exit code 1" in s.probable_cause


def test_prompt_contains_evidence_and_marks_logs_untrusted(
    runbook_index: RunbookIndex, crashloop_alert: Alert
) -> None:
    provider = StaticContextProvider.from_file(Path(EXAMPLES / "static-context.json"))
    ctx = asyncio.run(provider.gather(crashloop_alert))
    prompt = build_user_prompt(
        TriageInput(crashloop_alert, ctx, runbook_index.match(crashloop_alert))
    )
    for tag in ("<alert>", "<pods>", "<events>", "<logs>", "<rollout>", '<runbook id="pod-'):
        assert tag in prompt
    assert "PAYMENTS_API_URL" in prompt


def test_prompt_truncates_long_logs() -> None:
    ctx = _ctx(log_excerpt="x" * 50_000)
    prompt = build_user_prompt(TriageInput(make_alert(), ctx), max_log_chars=1000)
    assert len(prompt) < 3000


def test_schema_is_strict() -> None:
    assert SUMMARY_SCHEMA["additionalProperties"] is False
    assert set(SUMMARY_SCHEMA["required"]) == set(SUMMARY_SCHEMA["properties"])


def test_static_provider_falls_back_to_default_and_empty() -> None:
    provider = StaticContextProvider({"default": _ctx(log_excerpt="hello")})
    assert asyncio.run(provider.gather(make_alert())).log_excerpt == "hello"
    assert asyncio.run(StaticContextProvider({}).gather(make_alert())).is_empty()
