"""Claude via the official Anthropic Python SDK, with JSON-schema structured output."""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from runwise.llm.base import LLMError, TriageInput
from runwise.llm.prompt import SUMMARY_SCHEMA, SYSTEM_PROMPT, build_user_prompt
from runwise.models import TriageSummary

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        model: str,
        timeout_seconds: float = 30.0,
        max_output_tokens: int = 4000,
        client: Any | None = None,
    ) -> None:
        if client is None:
            import anthropic

            # The client reads ANTHROPIC_API_KEY (or an `ant auth login` profile) itself.
            client = anthropic.AsyncAnthropic(timeout=timeout_seconds, max_retries=1)
        self._client = client
        self._model = model
        self._max_tokens = max_output_tokens

    async def summarize(self, inp: TriageInput) -> TriageSummary:
        import anthropic
        from anthropic.types.beta import BetaTextBlock

        try:
            response = await self._client.beta.messages.create(
                model=self._model,
                max_tokens=self._max_tokens,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": build_user_prompt(inp)}],
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": SUMMARY_SCHEMA},
                },
                # If a safety classifier declines, the API retries on a fallback model
                # inside the same call instead of returning nothing.
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.APITimeoutError as exc:
            raise LLMError(f"anthropic request timed out: {exc}", outcome="timeout") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("anthropic rate limit hit", outcome="rate_limited") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"anthropic API error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"could not reach anthropic: {exc}") from exc

        if response.stop_reason == "refusal":
            raise LLMError("model declined the request", outcome="refused")
        if response.stop_reason == "max_tokens":
            raise LLMError("response hit max_tokens before finishing", outcome="invalid")
        text = next((b.text for b in response.content if isinstance(b, BetaTextBlock)), None)
        if not text:
            raise LLMError("response had no text block", outcome="invalid")
        try:
            return TriageSummary.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise LLMError(f"response did not match the schema: {exc}", outcome="invalid") from exc
