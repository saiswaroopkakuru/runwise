from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from runwise.app import build_engine, create_app
from runwise.config import Settings
from runwise.models import TriageReport, TriageSummary
from runwise.notify.slack import SlackNotifier, render_blocks
from tests.conftest import EXAMPLES, ROOT, load_example


def settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "context_provider": "static",
        "static_context_file": EXAMPLES / "static-context.json",
        "runbook_dir": ROOT / "runbooks",
        "dedup_ttl_seconds": 600,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(settings())) as c:
        yield c


def _wait_for_report(client: TestClient) -> dict[str, object]:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    client.portal.call(engine.drain)  # type: ignore[union-attr]
    reports = client.get("/api/reports").json()
    assert reports, "no report produced"
    report: dict[str, object] = reports[0]
    return report


def test_webhook_end_to_end(client: TestClient) -> None:
    resp = client.post("/webhook/alertmanager", json=load_example("alert-crashloop.json"))
    assert resp.status_code == 202
    assert resp.json()["accepted"] == 1

    report = _wait_for_report(client)
    assert report["alert_name"] == "KubePodCrashLooping"
    assert report["provider"] == "rule-based"
    summary = report["summary"]
    assert isinstance(summary, dict)
    assert "PAYMENTS_API_URL" in " ".join(summary["evidence"])

    one = client.get(f"/api/reports/{report['id']}")
    assert one.status_code == 200
    assert client.get("/api/reports/nope").status_code == 404


def test_duplicate_alert_is_not_retriaged(client: TestClient) -> None:
    payload = load_example("alert-oomkilled.json")
    assert client.post("/webhook/alertmanager", json=payload).json()["accepted"] == 1
    assert client.post("/webhook/alertmanager", json=payload).json()["accepted"] == 0


def test_invalid_payload_is_rejected(client: TestClient) -> None:
    assert client.post("/webhook/alertmanager", json={"alerts": "nope"}).status_code == 422


def test_metrics_and_health(client: TestClient) -> None:
    client.post("/webhook/alertmanager", json=load_example("alert-error-rate.json"))
    _wait_for_report(client)
    body = client.get("/metrics").text
    assert "runwise_alerts_received_total" in body
    assert "runwise_triage_duration_seconds_bucket" in body
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz").json()
    assert ready["runbooks"] >= 7


def test_bearer_token_required_when_configured() -> None:
    with TestClient(create_app(settings(webhook_token="s3cret"))) as c:
        payload = load_example("alert-crashloop.json")
        assert c.post("/webhook/alertmanager", json=payload).status_code == 401
        bad = {"Authorization": "Bearer wrong"}
        assert c.post("/webhook/alertmanager", json=payload, headers=bad).status_code == 401
        good = {"Authorization": "Bearer s3cret"}
        assert c.post("/webhook/alertmanager", json=payload, headers=good).status_code == 202


def test_unknown_providers_fail_fast(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="LLM provider"):
        build_engine(settings(llm_provider="gpt-magic"))
    with pytest.raises(ValueError, match="context provider"):
        build_engine(settings(context_provider="ssh"))


def _report() -> TriageReport:
    return TriageReport.model_validate(
        {
            "id": "abc",
            "alert_name": "X",
            "fingerprint": "f",
            "status": "firing",
            "severity": "critical",
            "namespace": "ns",
            "labels": {},
            "summary": TriageSummary(
                headline="X broke",
                probable_cause="cause",
                confidence="low",
                evidence=[],
                next_steps=["look"],
                escalate=True,
            ),
            "runbooks": [{"id": "r", "title": "Runbook", "score": 1.0, "url": "https://x/r.md"}],
            "context": {},
            "provider": "rule-based",
            "duration_ms": 12.0,
        }
    )


def test_slack_blocks() -> None:
    blocks = render_blocks(_report())
    text = str(blocks)
    assert "Escalate" in text and "<https://x/r.md|Runbook>" in text
    assert blocks[0]["type"] == "header"


def test_slack_send() -> None:
    import asyncio

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    notifier = SlackNotifier("https://hooks.slack.test/T/B/X", client=client)
    asyncio.run(notifier.send(_report()))
    assert seen[0].url.host == "hooks.slack.test"
