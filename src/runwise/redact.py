"""Scrub secrets out of logs and events before they leave the cluster.

Logs are the richest triage evidence and also the most likely place for a
token to leak. Everything sent to an external LLM goes through `Redactor`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

REDACTED = "[REDACTED]"

_DEFAULT_PATTERNS: tuple[str, ...] = (
    # key=value / key: value pairs whose key looks secret
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret)"
    r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)",
    # Authorization headers
    r"(?i)\b(authorization)(\s*[=:]\s*)(bearer|basic)\s+[A-Za-z0-9._~+/=-]+",
    # AWS access key ids
    r"\b(AKIA|ASIA)[0-9A-Z]{16}\b",
    # JWTs
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
    # Provider-style API keys (sk-..., ghp_..., xoxb-...)
    r"\b(sk-[A-Za-z0-9-_]{16,}|ghp_[A-Za-z0-9]{20,}|xox[abpr]-[A-Za-z0-9-]{10,})\b",
    # Connection strings with inline credentials
    r"(?i)\b([a-z][a-z0-9+.-]*://)([^:/\s]+):([^@/\s]+)@",
    # Email addresses
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
)


class Redactor:
    def __init__(self, extra_patterns: Iterable[str] = ()) -> None:
        self._kv = re.compile(_DEFAULT_PATTERNS[0])
        self._auth = re.compile(_DEFAULT_PATTERNS[1])
        self._conn = re.compile(_DEFAULT_PATTERNS[5])
        whole = [_DEFAULT_PATTERNS[i] for i in (2, 3, 4, 6)] + list(extra_patterns)
        self._whole = [re.compile(p) for p in whole]

    def __call__(self, text: str) -> str:
        if not text:
            return text
        text = self._kv.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
        text = self._auth.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)} {REDACTED}", text)
        text = self._conn.sub(lambda m: f"{m.group(1)}{m.group(2)}:{REDACTED}@", text)
        for pattern in self._whole:
            text = pattern.sub(REDACTED, text)
        return text
