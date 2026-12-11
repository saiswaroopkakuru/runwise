"""Runs the real Anthropic SDK against a mocked HTTP transport: no network, no key."""

import asyncio
import json
from typing import Any

import anthropic
import pytest

try:  # anthropic>=1.0 ships on httpx2; older releases use httpx
    import httpx2 as httpx
except ImportError:  # pragma: no cover
    import httpx  # type: ignore[no-redef]

from runwise.llm.anthropic_provider import FALLBACK_BETA, AnthropicProvider
from runwise.llm.base import LLMError, TriageInput
from runwise.models import Alert, ClusterContext

GOOD = {
    "headline": "checkout crash looping in shop",
    "probable_cause": "Missing PAYMENTS_API_URL after revision 37",
    "confidence": "high",
    "evidence": ["KeyError: 'PAYMENTS_API_URL'"],
    "next_steps": ["kubectl -n shop rollout undo deploy/checkout"],
    "escalate": False,
}


def _message(text: str, stop_reason: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "test-model",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 50},
    }


def _provider(handler: Any, captured: list[httpx.Request] | None = None) -> AnthropicProvider:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured.append(request)
        result: httpx.Response = handler(request)
        return result

    client = anthropic.AsyncAnthropic(
        api_key="test-key",
        base_url="http://anthropic.test",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(wrapped)),
    )
    return AnthropicProvider(model="test-model", client=client)


def _input(crashloop_alert: Alert) -> TriageInput:
    return TriageInput(crashloop_alert, ClusterContext(namespace="shop"))


def test_parses_structured_output(crashloop_alert: Alert) -> None:
    captured: list[httpx.Request] = []
    p = _provider(lambda r: httpx.Response(200, json=_message(json.dumps(GOOD))), captured)
    summary = asyncio.run(p.summarize(_input(crashloop_alert)))
    assert summary.confidence == "high"
    body = json.loads(captured[0].content)
    assert body["model"] == "test-model"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["fallbacks"] == "default"
    assert FALLBACK_BETA in captured[0].headers["anthropic-beta"]
    assert "KubePodCrashLooping" in body["messages"][0]["content"]


@pytest.mark.parametrize(
    ("response", "outcome"),
    [
        (httpx.Response(200, json=_message("not json")), "invalid"),
        (
            httpx.Response(200, json=_message(json.dumps({**GOOD, "confidence": "certain"}))),
            "invalid",
        ),
        (httpx.Response(200, json=_message("", stop_reason="refusal")), "refused"),
        (httpx.Response(200, json=_message("{", stop_reason="max_tokens")), "invalid"),
        (
            httpx.Response(
                429,
                json={
                    "type": "error",
                    "error": {"type": "rate_limit_error", "message": "slow down"},
                },
            ),
            "rate_limited",
        ),
        (
            httpx.Response(
                500, json={"type": "error", "error": {"type": "api_error", "message": "oops"}}
            ),
            "error",
        ),
    ],
)
def test_failures_become_llm_errors(
    crashloop_alert: Alert, response: httpx.Response, outcome: str
) -> None:
    p = _provider(lambda r: response)
    with pytest.raises(LLMError) as excinfo:
        asyncio.run(p.summarize(_input(crashloop_alert)))
    assert excinfo.value.outcome == outcome


def test_connection_error(crashloop_alert: Alert) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failure", request=request)

    with pytest.raises(LLMError):
        asyncio.run(_provider(boom).summarize(_input(crashloop_alert)))
