"""Serve canned cluster context from a JSON file.

Useful for demos, screenshots and tests without a cluster. The file maps an
alert name (or "namespace/pod") to a ClusterContext object; "default" is used
when nothing more specific matches.
"""

from __future__ import annotations

import json
from pathlib import Path

from runwise.models import Alert, ClusterContext


class StaticContextProvider:
    name = "static"

    def __init__(self, contexts: dict[str, ClusterContext]) -> None:
        self._contexts = contexts

    @classmethod
    def from_file(cls, path: Path) -> StaticContextProvider:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls({key: ClusterContext.model_validate(val) for key, val in data.items()})

    async def gather(self, alert: Alert) -> ClusterContext:
        keys = []
        if alert.namespace and alert.pod:
            keys.append(f"{alert.namespace}/{alert.pod}")
        keys += [alert.name, "default"]
        for key in keys:
            if key in self._contexts:
                ctx = self._contexts[key].model_copy(deep=True)
                ctx.namespace = ctx.namespace or alert.namespace
                return ctx
        return ClusterContext(namespace=alert.namespace)
