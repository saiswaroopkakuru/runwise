from __future__ import annotations

from typing import Protocol

from runwise.models import Alert, ClusterContext


class ContextProvider(Protocol):
    name: str

    async def gather(self, alert: Alert) -> ClusterContext: ...


class NullContextProvider:
    """Used when Runwise runs outside a cluster: triage from the alert alone."""

    name = "none"

    async def gather(self, alert: Alert) -> ClusterContext:
        return ClusterContext(namespace=alert.namespace)
