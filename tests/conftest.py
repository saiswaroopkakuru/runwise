from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from runwise.models import Alert, AlertmanagerWebhook
from runwise.runbooks import RunbookIndex

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def load_example(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((EXAMPLES / name).read_text())
    return data


@pytest.fixture
def runbook_index() -> RunbookIndex:
    return RunbookIndex.from_directory(ROOT / "runbooks")


@pytest.fixture
def crashloop_webhook() -> AlertmanagerWebhook:
    return AlertmanagerWebhook.model_validate(load_example("alert-crashloop.json"))


@pytest.fixture
def crashloop_alert(crashloop_webhook: AlertmanagerWebhook) -> Alert:
    return crashloop_webhook.alerts[0]


def make_alert(**labels: str) -> Alert:
    labels.setdefault("alertname", "TestAlert")
    return Alert.model_validate({"status": "firing", "labels": labels, "annotations": {}})
