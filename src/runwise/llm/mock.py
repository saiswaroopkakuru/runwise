"""A deterministic, rule-based summarizer.

It is the default provider (so the project runs with no API key) and the
fallback whenever an LLM call fails, times out or returns something invalid.
Triage must never be worse than "no triage" because a model was unavailable.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from runwise.llm.base import TriageInput
from runwise.models import TriageSummary

_ERROR_LINE = re.compile(r"(?i)\b(\w*error|\w*exception|fatal|panic|refused|timed? ?out|oom\w*)\b")
_BULLET = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(.*\S)\s*$")

RECENT_DEPLOY_WINDOW = timedelta(minutes=30)


class RuleBasedSummarizer:
    name = "rule-based"

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now

    async def summarize(self, inp: TriageInput) -> TriageSummary:
        return self.summarize_sync(inp)

    def summarize_sync(self, inp: TriageInput) -> TriageSummary:
        alert, ctx = inp.alert, inp.context
        parts = (alert.namespace, alert.pod or alert.workload)
        where = "/".join(x for x in parts if x) or "cluster"
        evidence: list[str] = []
        causes: list[tuple[int, str]] = []  # (weight, cause)

        for pod in ctx.pods:
            if pod.last_termination_reason == "OOMKilled":
                causes.append(
                    (
                        3,
                        f"Pod {pod.name} was OOMKilled: its memory limit is too low "
                        "for current load, or the process is leaking memory",
                    )
                )
                evidence.append(
                    f"{pod.name}: last terminated OOMKilled "
                    f"(exit {pod.last_exit_code}), {pod.restarts} restarts"
                )
            elif pod.waiting_reason in {"ImagePullBackOff", "ErrImagePull"}:
                causes.append(
                    (
                        3,
                        f"Pod {pod.name} cannot pull its image: a bad tag, a missing "
                        "image or registry credentials",
                    )
                )
                evidence.append(f"{pod.name}: waiting with {pod.waiting_reason}")
            elif pod.waiting_reason == "CrashLoopBackOff":
                code = pod.last_exit_code
                detail = f" with exit code {code}" if code is not None else ""
                causes.append(
                    (2, f"Pod {pod.name} is crashing on start{detail}; the container logs show why")
                )
                evidence.append(f"{pod.name}: CrashLoopBackOff, {pod.restarts} restarts")
            elif not pod.ready:
                evidence.append(f"{pod.name}: phase {pod.phase}, not ready")

        if ctx.rollout and ctx.rollout.changed_at:
            now = self._now or datetime.now(UTC)
            age = now - ctx.rollout.changed_at
            if timedelta(0) <= age <= RECENT_DEPLOY_WINDOW:
                minutes = int(age.total_seconds() // 60)
                causes.append(
                    (
                        2,
                        f"A rollout of {ctx.rollout.workload} {minutes} minutes ago "
                        f"(image {ctx.rollout.image}) is the most likely trigger",
                    )
                )
                evidence.append(
                    f"{ctx.rollout.workload} revision {ctx.rollout.revision} "
                    f"rolled out {minutes} min before triage"
                )

        for ev in ctx.events:
            if ev.type == "Warning" and len(evidence) < 6:
                evidence.append(f"event {ev.reason} x{ev.count} on {ev.object}: {ev.message[:160]}")

        log_hits = [ln.strip() for ln in ctx.log_excerpt.splitlines() if _ERROR_LINE.search(ln)]
        if log_hits:
            evidence.append(f"log: {log_hits[-1][:200]}")

        if not evidence:
            description = alert.annotations.get("description") or alert.annotations.get("summary")
            if description:
                evidence.append(f"alert says: {description}")

        steps = self._runbook_steps(inp)
        if not steps:
            steps = self._generic_steps(inp)

        causes.sort(key=lambda c: -c[0])
        if causes:
            cause = causes[0][1]
            confidence = "high" if causes[0][0] >= 3 else "medium"
        else:
            cause = (
                "Not enough cluster evidence to name a cause; start with the checks below "
                "and the alert's own query"
            )
            confidence = "low"

        summary_text = alert.annotations.get("summary") or alert.name
        return TriageSummary(
            headline=f"{alert.name} on {where}: {summary_text}",
            probable_cause=cause,
            confidence=confidence,
            evidence=evidence[:6],
            next_steps=steps[:6],
            escalate=alert.severity in {"critical", "page"} and confidence != "high",
        )

    @staticmethod
    def _runbook_steps(inp: TriageInput) -> list[str]:
        """Bullets from the runbook's Checks section, with $NAMESPACE/$POD/... filled in."""
        alert = inp.alert
        values = {
            "$NAMESPACE": alert.namespace,
            "$POD": alert.pod,
            "$APP": alert.workload or alert.labels.get("container"),
            "$NODE": alert.labels.get("node"),
        }
        steps: list[str] = []
        for rb in inp.runbooks:
            in_section = False
            for line in rb.body.splitlines():
                if line.startswith("## "):
                    in_section = line[3:].strip().lower() in {"checks", "triage", "diagnosis"}
                    continue
                if in_section and (m := _BULLET.match(line)):
                    step = m.group(1)
                    for placeholder, value in values.items():
                        if value:
                            step = step.replace(placeholder, value)
                    steps.append(step)
            if steps:
                break
        return steps

    @staticmethod
    def _generic_steps(inp: TriageInput) -> list[str]:
        ns = inp.alert.namespace or "<namespace>"
        target = inp.alert.pod or inp.alert.workload or "<workload>"
        return [
            f"kubectl -n {ns} get pods -o wide | grep {target}",
            f"kubectl -n {ns} describe pod {target}",
            f"kubectl -n {ns} logs {target} --previous --tail=100",
            f"kubectl -n {ns} get events --sort-by=.lastTimestamp | tail -20",
            "Open the alert's generator URL in Prometheus and check when the trend started",
        ]
