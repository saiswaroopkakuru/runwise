"""Gather evidence for an alert from the Kubernetes API (read-only).

Needs get/list on pods, pods/log, events, replicasets and deployments; the Helm
chart ships exactly that ClusterRole. The official client is synchronous, so each
call runs in a worker thread and the whole gather is bounded by a timeout.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from runwise import metrics
from runwise.models import (
    Alert,
    ClusterContext,
    KubeEvent,
    PodSnapshot,
    RolloutInfo,
)
from runwise.redact import Redactor

log = logging.getLogger(__name__)

REVISION_ANNOTATION = "deployment.kubernetes.io/revision"


class KubernetesContextProvider:
    name = "kubernetes"

    def __init__(
        self,
        core_api: Any,
        apps_api: Any,
        redactor: Redactor,
        log_tail_lines: int = 80,
        max_events: int = 15,
        max_pods: int = 5,
        timeout_seconds: float = 8.0,
    ) -> None:
        self._core = core_api
        self._apps = apps_api
        self._redact = redactor
        self._tail = log_tail_lines
        self._max_events = max_events
        self._max_pods = max_pods
        self._timeout = timeout_seconds

    @classmethod
    def from_environment(cls, redactor: Redactor, **kwargs: Any) -> KubernetesContextProvider:
        from kubernetes import client, config

        try:
            config.load_incluster_config()  # type: ignore[no-untyped-call]
        except config.ConfigException:
            config.load_kube_config()  # type: ignore[no-untyped-call]
        return cls(client.CoreV1Api(), client.AppsV1Api(), redactor, **kwargs)

    async def gather(self, alert: Alert) -> ClusterContext:
        ctx = ClusterContext(namespace=alert.namespace)
        if not alert.namespace:
            ctx.errors.append("alert has no namespace label; skipped cluster lookup")
            return ctx
        try:
            await asyncio.wait_for(asyncio.to_thread(self._fill, alert, ctx), self._timeout)
        except TimeoutError:
            metrics.CONTEXT_ERRORS.labels(source="timeout").inc()
            ctx.errors.append(f"cluster lookup timed out after {self._timeout:.0f}s")
        return ctx

    # --- synchronous helpers (run in a thread) -------------------------------------------

    def _fill(self, alert: Alert, ctx: ClusterContext) -> None:
        ns = alert.namespace
        assert ns is not None
        pods = self._find_pods(alert, ns, ctx)
        ctx.pods = [self._snapshot(p) for p in pods]
        names = [p.metadata.name for p in pods] or [n for n in (alert.workload,) if n]
        ctx.events = self._events(ns, names, ctx)
        if pods:
            ctx.log_excerpt = self._logs(ns, pods, ctx)
            ctx.rollout = self._rollout(ns, pods[0], ctx)

    def _find_pods(self, alert: Alert, ns: str, ctx: ClusterContext) -> list[Any]:
        try:
            if alert.pod:
                return [self._core.read_namespaced_pod(alert.pod, ns)]
            workload = alert.workload
            if not workload:
                return []
            selector = self._deployment_selector(ns, workload) or f"app={workload}"
            result = self._core.list_namespaced_pod(ns, label_selector=selector)
            return list(result.items)[: self._max_pods]
        except Exception as exc:
            self._error(ctx, "pods", exc)
            return []

    def _deployment_selector(self, ns: str, name: str) -> str | None:
        try:
            dep = self._apps.read_namespaced_deployment(name, ns)
        except Exception:
            return None
        labels = (dep.spec.selector.match_labels or {}) if dep.spec.selector else {}
        return ",".join(f"{k}={v}" for k, v in sorted(labels.items())) or None

    @staticmethod
    def _snapshot(pod: Any) -> PodSnapshot:
        statuses = pod.status.container_statuses or []
        restarts = sum(cs.restart_count or 0 for cs in statuses)
        ready = bool(statuses) and all(cs.ready for cs in statuses)
        term_reason = exit_code = waiting = None
        for cs in statuses:
            last = cs.last_state.terminated if cs.last_state else None
            if last is not None:
                term_reason, exit_code = last.reason, last.exit_code
            if cs.state and cs.state.waiting:
                waiting = cs.state.waiting.reason
        return PodSnapshot(
            name=pod.metadata.name,
            phase=pod.status.phase or "Unknown",
            ready=ready,
            restarts=restarts,
            node=pod.spec.node_name if pod.spec else None,
            last_termination_reason=term_reason,
            last_exit_code=exit_code,
            waiting_reason=waiting,
        )

    def _events(self, ns: str, names: list[str], ctx: ClusterContext) -> list[KubeEvent]:
        events: list[KubeEvent] = []
        for name in names:
            try:
                result = self._core.list_namespaced_event(
                    ns, field_selector=f"involvedObject.name={name}"
                )
            except Exception as exc:
                self._error(ctx, "events", exc)
                continue
            for ev in result.items:
                obj = ev.involved_object
                events.append(
                    KubeEvent(
                        type=ev.type or "Normal",
                        reason=ev.reason or "",
                        message=self._redact(ev.message or ""),
                        object=f"{obj.kind}/{obj.name}" if obj else name,
                        count=ev.count or 1,
                        last_seen=ev.last_timestamp or ev.event_time,
                    )
                )
        events.sort(key=lambda e: (e.type != "Warning", -(_ts(e.last_seen))))
        return events[: self._max_events]

    def _logs(self, ns: str, pods: list[Any], ctx: ClusterContext) -> str:
        # Prefer the pod that restarted most: its previous container usually holds the crash.
        pod = max(
            pods,
            key=lambda p: sum(cs.restart_count or 0 for cs in (p.status.container_statuses or [])),
        )
        restarted = any((cs.restart_count or 0) > 0 for cs in (pod.status.container_statuses or []))
        for previous in [True, False] if restarted else [False]:
            try:
                text = self._core.read_namespaced_pod_log(
                    pod.metadata.name, ns, tail_lines=self._tail, previous=previous
                )
            except Exception as exc:
                if not previous:
                    self._error(ctx, "logs", exc)
                continue
            if text:
                label = "previous container" if previous else "current container"
                return f"# {pod.metadata.name} ({label})\n{self._redact(text)}"
        return ""

    def _rollout(self, ns: str, pod: Any, ctx: ClusterContext) -> RolloutInfo | None:
        owners = pod.metadata.owner_references or []
        rs_ref = next((o for o in owners if o.kind == "ReplicaSet"), None)
        if rs_ref is None:
            return None
        try:
            rs = self._apps.read_namespaced_replica_set(rs_ref.name, ns)
            dep_ref = next(
                (o for o in (rs.metadata.owner_references or []) if o.kind == "Deployment"), None
            )
            if dep_ref is None:
                return None
            dep = self._apps.read_namespaced_deployment(dep_ref.name, ns)
        except Exception as exc:
            self._error(ctx, "rollout", exc)
            return None
        containers = dep.spec.template.spec.containers or []
        return RolloutInfo(
            workload=f"deployment/{dep.metadata.name}",
            revision=(dep.metadata.annotations or {}).get(REVISION_ANNOTATION),
            image=containers[0].image if containers else None,
            changed_at=rs.metadata.creation_timestamp,
            desired_replicas=dep.spec.replicas,
            ready_replicas=dep.status.ready_replicas or 0,
        )

    def _error(self, ctx: ClusterContext, source: str, exc: Exception) -> None:
        metrics.CONTEXT_ERRORS.labels(source=source).inc()
        reason = getattr(exc, "reason", None) or type(exc).__name__
        ctx.errors.append(f"{source}: {reason}")
        log.warning("context lookup failed (%s): %s", source, exc)


def _ts(value: datetime | None) -> float:
    return value.timestamp() if value else 0.0
