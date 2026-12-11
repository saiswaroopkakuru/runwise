"""Post reports to a Slack incoming webhook using Block Kit."""

from __future__ import annotations

from typing import Any

import httpx

from runwise.models import TriageReport

_CONFIDENCE_ICON = {
    "high": ":large_green_circle:",
    "medium": ":large_yellow_circle:",
    "low": ":red_circle:",
}


def render_blocks(report: TriageReport) -> list[dict[str, Any]]:
    s = report.summary
    evidence = "\n".join(f"- {e}" for e in s.evidence) or "_none gathered_"
    steps = "\n".join(f"{i}. {step}" for i, step in enumerate(s.next_steps, 1))
    runbooks = (
        ", ".join(f"<{r.url}|{r.title}>" if r.url else r.title for r in report.runbooks)
        or "none matched"
    )
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": s.headline[:150]}},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Probable cause* {_CONFIDENCE_ICON[s.confidence]} {s.confidence}\n"
                f"{s.probable_cause}",
            },
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Evidence*\n{evidence}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Next steps*\n{steps}"}},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Runbooks: {runbooks} | severity {report.severity} | "
                    f"{report.provider}{' (fallback)' if report.fallback_used else ''} | "
                    f"{report.duration_ms:.0f} ms",
                }
            ],
        },
    ]
    if s.escalate:
        blocks.insert(
            1,
            {"type": "section", "text": {"type": "mrkdwn", "text": ":rotating_light: *Escalate*"}},
        )
    return blocks


class SlackNotifier:
    name = "slack"

    def __init__(self, webhook_url: str, client: httpx.AsyncClient | None = None) -> None:
        self._url = webhook_url
        self._client = client or httpx.AsyncClient(timeout=5.0)

    async def send(self, report: TriageReport) -> None:
        payload = {"text": report.summary.headline, "blocks": render_blocks(report)}
        response = await self._client.post(self._url, json=payload)
        response.raise_for_status()

    async def aclose(self) -> None:
        await self._client.aclose()
