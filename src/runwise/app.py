"""FastAPI app: the Alertmanager webhook, a small read API and /metrics."""

from __future__ import annotations

import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from runwise import __version__, metrics
from runwise.config import Settings
from runwise.context.base import ContextProvider, NullContextProvider
from runwise.context.static import StaticContextProvider
from runwise.dedup import TTLDeduper
from runwise.engine import TriageEngine
from runwise.llm.base import LLMProvider
from runwise.llm.mock import RuleBasedSummarizer
from runwise.models import AlertmanagerWebhook, TriageReport
from runwise.notify.base import LogNotifier, Notifier
from runwise.notify.slack import SlackNotifier
from runwise.redact import Redactor
from runwise.runbooks import RunbookIndex
from runwise.store import ReportStore

log = logging.getLogger(__name__)


def build_context_provider(settings: Settings, redactor: Redactor) -> ContextProvider:
    if settings.context_provider == "kubernetes":
        from runwise.context.kubernetes import KubernetesContextProvider

        return KubernetesContextProvider.from_environment(
            redactor,
            log_tail_lines=settings.log_tail_lines,
            max_events=settings.max_events,
            timeout_seconds=settings.context_timeout_seconds,
        )
    if settings.context_provider == "static":
        if settings.static_context_file is None:
            raise ValueError("RUNWISE_STATIC_CONTEXT_FILE is required for the static provider")
        return StaticContextProvider.from_file(settings.static_context_file)
    if settings.context_provider == "none":
        return NullContextProvider()
    raise ValueError(f"unknown context provider {settings.context_provider!r}")


def build_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "anthropic":
        from runwise.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_output_tokens=settings.llm_max_output_tokens,
        )
    if settings.llm_provider == "mock":
        return RuleBasedSummarizer()
    raise ValueError(f"unknown LLM provider {settings.llm_provider!r}")


def build_engine(settings: Settings) -> TriageEngine:
    redactor = Redactor(settings.extra_redact_patterns)
    notifiers: list[Notifier] = [LogNotifier()]
    if settings.slack_webhook_url:
        notifiers.append(SlackNotifier(settings.slack_webhook_url))
    return TriageEngine(
        context_provider=build_context_provider(settings, redactor),
        llm=build_llm(settings),
        runbooks=RunbookIndex.from_directory(settings.runbook_dir, settings.runbook_base_url),
        store=ReportStore(settings.report_history),
        notifiers=notifiers,
        deduper=TTLDeduper(settings.dedup_ttl_seconds),
        max_concurrent=settings.max_concurrent_triage,
        llm_timeout_seconds=settings.llm_timeout_seconds + 15,
        triage_resolved=settings.triage_resolved,
    )


def get_engine(request: Request) -> TriageEngine:
    engine: TriageEngine = request.app.state.engine
    return engine


EngineDep = Annotated[TriageEngine, Depends(get_engine)]


def create_app(settings: Settings | None = None, engine: TriageEngine | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = engine or build_engine(settings)
        log.info(
            "runwise %s ready: llm=%s context=%s runbooks=%d",
            __version__,
            app.state.engine.llm.name,
            app.state.engine.context_provider.name,
            len(app.state.engine.runbooks),
        )
        yield
        await app.state.engine.drain(wait_seconds=10)

    app = FastAPI(
        title="Runwise",
        version=__version__,
        description="AI-assisted incident triage for Kubernetes alerts.",
        lifespan=lifespan,
    )

    def check_token(authorization: Annotated[str | None, Header()] = None) -> None:
        if settings.webhook_token is None:
            return
        expected = f"Bearer {settings.webhook_token}"
        if authorization is None or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing bearer token")

    @app.post(
        "/webhook/alertmanager",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(check_token)],
    )
    async def alertmanager_webhook(
        payload: AlertmanagerWebhook, engine_: EngineDep
    ) -> dict[str, object]:
        accepted = engine_.accept(payload)
        return {
            "received": len(payload.alerts),
            "accepted": len(accepted),
            "fingerprints": accepted,
        }

    @app.get("/api/reports")
    async def list_reports(
        engine_: EngineDep, limit: Annotated[int, Query(ge=1, le=200)] = 20
    ) -> list[TriageReport]:
        return engine_.store.recent(limit)

    @app.get("/api/reports/{report_id}")
    async def get_report(report_id: str, engine_: EngineDep) -> TriageReport:
        report = engine_.store.get(report_id)
        if report is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "report not found")
        return report

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(engine_: EngineDep) -> dict[str, object]:
        return {"status": "ready", "runbooks": len(engine_.runbooks), "pending": engine_.pending}

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        return Response(generate_latest(metrics.REGISTRY), media_type=CONTENT_TYPE_LATEST)

    return app
