"""Settings, read once from environment variables (12-factor style)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    # LLM
    llm_provider: str = "mock"  # "mock" | "anthropic"
    llm_model: str = "claude-sonnet-5-5"
    llm_timeout_seconds: float = 30.0
    llm_max_output_tokens: int = 4000

    # Cluster context
    context_provider: str = "none"  # "none" | "kubernetes" | "static"
    static_context_file: Path | None = None
    log_tail_lines: int = 80
    max_events: int = 15
    context_timeout_seconds: float = 8.0

    # Runbooks
    runbook_dir: Path = Path("runbooks")
    runbook_base_url: str | None = None

    # Pipeline
    max_concurrent_triage: int = 4
    dedup_ttl_seconds: int = 900
    report_history: int = 200
    triage_resolved: bool = False

    # Delivery
    slack_webhook_url: str | None = None

    # API
    webhook_token: str | None = None
    log_level: str = "INFO"
    extra_redact_patterns: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> Settings:
        static_file = os.environ.get("RUNWISE_STATIC_CONTEXT_FILE")
        redact = os.environ.get("RUNWISE_EXTRA_REDACT_PATTERNS", "")
        return cls(
            llm_provider=os.environ.get("RUNWISE_LLM_PROVIDER", "mock").lower(),
            llm_model=os.environ.get("RUNWISE_LLM_MODEL", cls.llm_model),
            llm_timeout_seconds=_env_float("RUNWISE_LLM_TIMEOUT_SECONDS", 30.0),
            llm_max_output_tokens=_env_int("RUNWISE_LLM_MAX_OUTPUT_TOKENS", 4000),
            context_provider=os.environ.get("RUNWISE_CONTEXT_PROVIDER", "none").lower(),
            static_context_file=Path(static_file) if static_file else None,
            log_tail_lines=_env_int("RUNWISE_LOG_TAIL_LINES", 80),
            max_events=_env_int("RUNWISE_MAX_EVENTS", 15),
            context_timeout_seconds=_env_float("RUNWISE_CONTEXT_TIMEOUT_SECONDS", 8.0),
            runbook_dir=Path(os.environ.get("RUNWISE_RUNBOOK_DIR", "runbooks")),
            runbook_base_url=os.environ.get("RUNWISE_RUNBOOK_BASE_URL") or None,
            max_concurrent_triage=_env_int("RUNWISE_MAX_CONCURRENT_TRIAGE", 4),
            dedup_ttl_seconds=_env_int("RUNWISE_DEDUP_TTL_SECONDS", 900),
            report_history=_env_int("RUNWISE_REPORT_HISTORY", 200),
            triage_resolved=_env_bool("RUNWISE_TRIAGE_RESOLVED", False),
            slack_webhook_url=os.environ.get("RUNWISE_SLACK_WEBHOOK_URL") or None,
            webhook_token=os.environ.get("RUNWISE_WEBHOOK_TOKEN") or None,
            log_level=os.environ.get("RUNWISE_LOG_LEVEL", "INFO").upper(),
            extra_redact_patterns=[p for p in redact.split(";;") if p],
        )
