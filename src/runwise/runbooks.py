"""Markdown runbooks with YAML front matter, and a small scorer that picks the right ones.

A runbook file looks like:

    ---
    id: pod-crashlooping
    title: Pod is crash looping
    alerts: [KubePodCrashLooping]
    labels: {team: payments}      # optional: all must match
    keywords: [crashloop, backoff, restart]
    ---
    ## Checks
    ...
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from runwise.models import Alert, RunbookRef

log = logging.getLogger(__name__)

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.DOTALL)
_WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Runbook:
    id: str
    title: str
    body: str
    path: Path
    alerts: frozenset[str] = frozenset()
    labels: dict[str, str] = field(default_factory=dict)
    keywords: frozenset[str] = frozenset()

    def excerpt(self, max_chars: int = 2500) -> str:
        body = self.body.strip()
        return body if len(body) <= max_chars else body[:max_chars].rsplit("\n", 1)[0] + "\n..."


def _tokens(text: str) -> set[str]:
    # Split CamelCase alert names so "KubePodCrashLooping" yields "crash", "looping", ...
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return set(_WORD.findall(spaced.lower()))


def parse_runbook(path: Path) -> Runbook:
    raw = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER.match(raw)
    if not match:
        raise ValueError(f"{path}: missing YAML front matter")
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict) or "id" not in meta or "title" not in meta:
        raise ValueError(f"{path}: front matter needs at least 'id' and 'title'")
    return Runbook(
        id=str(meta["id"]),
        title=str(meta["title"]),
        body=match.group(2),
        path=path,
        alerts=frozenset(str(a) for a in meta.get("alerts", [])),
        labels={str(k): str(v) for k, v in (meta.get("labels") or {}).items()},
        keywords=frozenset(str(k).lower() for k in meta.get("keywords", [])),
    )


class RunbookIndex:
    """Loads every *.md under a directory and ranks runbooks for an alert."""

    def __init__(self, runbooks: list[Runbook], base_url: str | None = None) -> None:
        ids = [r.id for r in runbooks]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate runbook ids")
        self._runbooks = runbooks
        self._base_url = base_url.rstrip("/") if base_url else None

    @classmethod
    def from_directory(cls, directory: Path, base_url: str | None = None) -> RunbookIndex:
        runbooks: list[Runbook] = []
        if not directory.is_dir():
            log.warning("runbook directory %s not found; continuing with none", directory)
            return cls([], base_url)
        for path in sorted(directory.rglob("*.md")):
            # Skip README files and hidden paths (ConfigMap mounts add "..<timestamp>/" copies).
            relative = path.relative_to(directory)
            if path.name.lower() == "readme.md" or any(
                part.startswith(".") for part in relative.parts
            ):
                continue
            try:
                runbooks.append(parse_runbook(path))
            except (ValueError, yaml.YAMLError) as exc:
                log.error("skipping runbook %s: %s", path, exc)
        log.info("loaded %d runbooks from %s", len(runbooks), directory)
        return cls(runbooks, base_url)

    def __len__(self) -> int:
        return len(self._runbooks)

    def get(self, runbook_id: str) -> Runbook | None:
        return next((r for r in self._runbooks if r.id == runbook_id), None)

    def score(self, runbook: Runbook, alert: Alert) -> float:
        if runbook.labels and any(alert.labels.get(k) != v for k, v in runbook.labels.items()):
            return 0.0
        score = 0.0
        if alert.name in runbook.alerts:
            score += 1.0
        if runbook.labels:
            score += 0.2
        if runbook.keywords:
            text = " ".join([alert.name, *alert.annotations.values()])
            overlap = len(runbook.keywords & _tokens(text))
            score += min(0.5, 0.15 * overlap)
        return round(score, 3)

    def match(self, alert: Alert, limit: int = 2, min_score: float = 0.3) -> list[Runbook]:
        scored = [(self.score(r, alert), r) for r in self._runbooks]
        ranked = sorted((s for s in scored if s[0] >= min_score), key=lambda s: (-s[0], s[1].id))
        return [r for _, r in ranked[:limit]]

    def ref(self, runbook: Runbook, alert: Alert) -> RunbookRef:
        url = f"{self._base_url}/{runbook.path.name}" if self._base_url else None
        return RunbookRef(
            id=runbook.id, title=runbook.title, score=self.score(runbook, alert), url=url
        )
