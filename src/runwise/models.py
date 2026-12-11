"""Data models: the Alertmanager webhook payload in, the triage report out."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AlertStatus(StrEnum):
    FIRING = "firing"
    RESOLVED = "resolved"


class Alert(BaseModel):
    """One alert inside an Alertmanager webhook (payload version 4)."""

    model_config = ConfigDict(extra="ignore")

    status: AlertStatus
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: datetime | None = None
    endsAt: datetime | None = None
    generatorURL: str = ""
    fingerprint: str = ""

    @property
    def name(self) -> str:
        return self.labels.get("alertname", "UnknownAlert")

    @property
    def severity(self) -> str:
        return self.labels.get("severity", "unknown")

    @property
    def namespace(self) -> str | None:
        return self.labels.get("namespace")

    @property
    def pod(self) -> str | None:
        return self.labels.get("pod")

    @property
    def workload(self) -> str | None:
        """Best guess at the owning workload from common kube-state-metrics labels."""
        for key in ("deployment", "statefulset", "daemonset", "job_name", "service", "app"):
            if value := self.labels.get(key):
                return value
        return None

    def stable_fingerprint(self) -> str:
        """Alertmanager's fingerprint if present, otherwise a hash of the sorted labels."""
        if self.fingerprint:
            return self.fingerprint
        joined = ",".join(f"{k}={v}" for k, v in sorted(self.labels.items()))
        return hashlib.sha256(joined.encode()).hexdigest()[:16]


class AlertmanagerWebhook(BaseModel):
    """The JSON body Alertmanager POSTs to a webhook receiver."""

    model_config = ConfigDict(extra="ignore")

    version: str = "4"
    groupKey: str = ""
    truncatedAlerts: int = 0
    status: AlertStatus
    receiver: str = ""
    groupLabels: dict[str, str] = Field(default_factory=dict)
    commonLabels: dict[str, str] = Field(default_factory=dict)
    commonAnnotations: dict[str, str] = Field(default_factory=dict)
    externalURL: str = ""
    alerts: list[Alert] = Field(default_factory=list)


class PodSnapshot(BaseModel):
    name: str
    phase: str
    ready: bool
    restarts: int
    node: str | None = None
    last_termination_reason: str | None = None
    last_exit_code: int | None = None
    waiting_reason: str | None = None


class KubeEvent(BaseModel):
    type: str
    reason: str
    message: str
    object: str
    count: int = 1
    last_seen: datetime | None = None


class RolloutInfo(BaseModel):
    workload: str
    revision: str | None = None
    image: str | None = None
    changed_at: datetime | None = None
    desired_replicas: int | None = None
    ready_replicas: int | None = None


class ClusterContext(BaseModel):
    """Evidence gathered from the cluster for one alert."""

    namespace: str | None = None
    pods: list[PodSnapshot] = Field(default_factory=list)
    events: list[KubeEvent] = Field(default_factory=list)
    log_excerpt: str = ""
    rollout: RolloutInfo | None = None
    errors: list[str] = Field(default_factory=list)

    def is_empty(self) -> bool:
        return not (self.pods or self.events or self.log_excerpt or self.rollout)


class RunbookRef(BaseModel):
    id: str
    title: str
    score: float
    url: str | None = None


class TriageSummary(BaseModel):
    """What the LLM (or the rule-based fallback) must return. Kept small on purpose."""

    model_config = ConfigDict(extra="forbid")

    headline: str
    probable_cause: str
    confidence: str = Field(pattern="^(low|medium|high)$")
    evidence: list[str]
    next_steps: list[str]
    escalate: bool


class TriageReport(BaseModel):
    id: str
    alert_name: str
    fingerprint: str
    status: AlertStatus
    severity: str
    namespace: str | None
    labels: dict[str, Any]
    summary: TriageSummary
    runbooks: list[RunbookRef]
    context: ClusterContext
    provider: str
    fallback_used: bool = False
    duration_ms: float
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
