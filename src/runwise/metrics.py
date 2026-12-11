"""Prometheus metrics for Runwise itself. The triage service is on the alert path, so it
needs its own SLOs: if triage is slow or failing, on-call is flying blind."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry(auto_describe=True)

ALERTS_RECEIVED = Counter(
    "runwise_alerts_received_total",
    "Alerts received from Alertmanager, by status.",
    ["status"],
    registry=REGISTRY,
)
ALERTS_SKIPPED = Counter(
    "runwise_alerts_skipped_total",
    "Alerts not triaged, by reason (duplicate, resolved, queue_full).",
    ["reason"],
    registry=REGISTRY,
)
TRIAGE_TOTAL = Counter(
    "runwise_triage_total",
    "Completed triage runs, by outcome (success, degraded, error).",
    ["outcome"],
    registry=REGISTRY,
)
TRIAGE_DURATION = Histogram(
    "runwise_triage_duration_seconds",
    "End-to-end time from alert received to report stored.",
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60),
    registry=REGISTRY,
)
STAGE_DURATION = Histogram(
    "runwise_stage_duration_seconds",
    "Time spent in each pipeline stage.",
    ["stage"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
    registry=REGISTRY,
)
LLM_REQUESTS = Counter(
    "runwise_llm_requests_total",
    "LLM calls, by provider and outcome (ok, error, timeout, invalid).",
    ["provider", "outcome"],
    registry=REGISTRY,
)
LLM_FALLBACKS = Counter(
    "runwise_llm_fallback_total",
    "Times the rule-based summarizer stood in for a failed LLM call.",
    registry=REGISTRY,
)
CONTEXT_ERRORS = Counter(
    "runwise_context_errors_total",
    "Errors while gathering cluster context, by source.",
    ["source"],
    registry=REGISTRY,
)
IN_FLIGHT = Gauge(
    "runwise_triage_in_flight",
    "Triage runs currently executing.",
    registry=REGISTRY,
)
RUNBOOKS_LOADED = Gauge(
    "runwise_runbooks_loaded",
    "Runbooks currently loaded.",
    registry=REGISTRY,
)
