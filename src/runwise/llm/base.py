from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from runwise.models import Alert, ClusterContext, TriageSummary
from runwise.runbooks import Runbook


class LLMError(RuntimeError):
    """Any failure that should make the engine fall back to the rule-based summarizer."""

    def __init__(self, message: str, outcome: str = "error") -> None:
        super().__init__(message)
        self.outcome = outcome


@dataclass
class TriageInput:
    alert: Alert
    context: ClusterContext
    runbooks: list[Runbook] = field(default_factory=list)


class LLMProvider(Protocol):
    name: str

    async def summarize(self, inp: TriageInput) -> TriageSummary: ...
