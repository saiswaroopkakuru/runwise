"""KubernetesContextProvider against a fake API that mimics the official client's objects."""

import asyncio
import time
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from typing import Any

from runwise.context.kubernetes import KubernetesContextProvider
from runwise.redact import Redactor
from tests.conftest import make_alert

T0 = datetime(2026, 12, 11, 14, 0, tzinfo=UTC)


class ApiError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _pod(name: str, restarts: int, reason: str | None = "Error") -> NS:
    terminated = NS(reason=reason, exit_code=1) if reason else None
    return NS(
        metadata=NS(name=name, owner_references=[NS(kind="ReplicaSet", name="api-5f6")]),
        spec=NS(node_name="node-a"),
        status=NS(
            phase="Running",
            container_statuses=[
                NS(
                    restart_count=restarts,
                    ready=False,
                    last_state=NS(terminated=terminated),
                    state=NS(waiting=NS(reason="CrashLoopBackOff")),
                )
            ],
        ),
    )


class FakeCore:
    def __init__(self, fail_logs: bool = False, slow: bool = False) -> None:
        self.fail_logs = fail_logs
        self.slow = slow
        self.log_calls: list[tuple[str, bool]] = []

    def read_namespaced_pod(self, name: str, ns: str) -> NS:
        if self.slow:
            time.sleep(0.5)
        return _pod(name, restarts=4)

    def list_namespaced_pod(self, ns: str, label_selector: str) -> NS:
        assert label_selector == "app=api,tier=web"
        return NS(items=[_pod("api-1", 0, None), _pod("api-2", 6)])

    def list_namespaced_event(self, ns: str, field_selector: str) -> NS:
        name = field_selector.split("=", 1)[1]
        return NS(
            items=[
                NS(
                    type="Normal",
                    reason="Pulled",
                    message="pulled image",
                    count=1,
                    involved_object=NS(kind="Pod", name=name),
                    last_timestamp=T0,
                    event_time=None,
                ),
                NS(
                    type="Warning",
                    reason="BackOff",
                    message="token=abc123 back-off",
                    count=9,
                    involved_object=NS(kind="Pod", name=name),
                    last_timestamp=T0,
                    event_time=None,
                ),
            ]
        )

    def read_namespaced_pod_log(self, name: str, ns: str, tail_lines: int, previous: bool) -> str:
        self.log_calls.append((name, previous))
        if self.fail_logs:
            raise ApiError("Forbidden")
        return "ERROR password=hunter2 crashed\n" if previous else ""


class FakeApps:
    def read_namespaced_deployment(self, name: str, ns: str) -> NS:
        return NS(
            metadata=NS(name="api", annotations={"deployment.kubernetes.io/revision": "12"}),
            spec=NS(
                replicas=3,
                selector=NS(match_labels={"tier": "web", "app": "api"}),
                template=NS(spec=NS(containers=[NS(image="api:1.4.2")])),
            ),
            status=NS(ready_replicas=1),
        )

    def read_namespaced_replica_set(self, name: str, ns: str) -> NS:
        return NS(
            metadata=NS(creation_timestamp=T0, owner_references=[NS(kind="Deployment", name="api")])
        )


def provider(core: Any, **kw: Any) -> KubernetesContextProvider:
    return KubernetesContextProvider(core, FakeApps(), Redactor(), **kw)


def test_gathers_pod_events_logs_and_rollout() -> None:
    core = FakeCore()
    alert = make_alert(alertname="KubePodCrashLooping", namespace="shop", pod="api-9")
    ctx = asyncio.run(provider(core).gather(alert))
    pod = ctx.pods[0]
    assert (pod.name, pod.restarts, pod.waiting_reason, pod.last_exit_code) == (
        "api-9",
        4,
        "CrashLoopBackOff",
        1,
    )
    assert ctx.events[0].type == "Warning"  # warnings sort first
    assert "abc123" not in ctx.events[0].message  # redacted
    assert "previous container" in ctx.log_excerpt
    assert "hunter2" not in ctx.log_excerpt
    assert ctx.rollout is not None
    assert (ctx.rollout.revision, ctx.rollout.image, ctx.rollout.ready_replicas) == (
        "12",
        "api:1.4.2",
        1,
    )
    assert ctx.errors == []


def test_finds_pods_by_deployment_selector_and_reads_most_restarted() -> None:
    core = FakeCore()
    alert = make_alert(alertname="HTTPErrorRateHigh", namespace="shop", deployment="api")
    ctx = asyncio.run(provider(core).gather(alert))
    assert [p.name for p in ctx.pods] == ["api-1", "api-2"]
    assert core.log_calls[0] == ("api-2", True)


def test_errors_are_recorded_not_raised() -> None:
    alert = make_alert(namespace="shop", pod="api-9")
    ctx = asyncio.run(provider(FakeCore(fail_logs=True)).gather(alert))
    assert ctx.pods  # other evidence still gathered
    assert ctx.errors == ["logs: Forbidden"]


def test_timeout_is_bounded() -> None:
    alert = make_alert(namespace="shop", pod="api-9")
    ctx = asyncio.run(provider(FakeCore(slow=True), timeout_seconds=0.05).gather(alert))
    assert "timed out" in ctx.errors[0]


def test_alert_without_namespace_is_skipped() -> None:
    ctx = asyncio.run(provider(FakeCore()).gather(make_alert(alertname="KubeNodeNotReady")))
    assert ctx.is_empty()
    assert "no namespace" in ctx.errors[0]
