"""Trigger flaky-api chaos from inside its own container (no curl in the image).

    python chaos.py errors rate=0.3
    python chaos.py latency ms=800
    python chaos.py leak mb=20 interval=5
    python chaos.py crash
    python chaos.py reset

Used by the repo Makefile through `kubectl exec`, once per pod, so every replica misbehaves.
"""

from __future__ import annotations

import os
import sys
import urllib.request
from urllib.parse import urlencode

ACTIONS = {"errors", "latency", "leak", "crash", "reset"}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ACTIONS:
        print(f"usage: chaos.py {{{'|'.join(sorted(ACTIONS))}}} [key=value ...]", file=sys.stderr)
        return 2
    params = dict(arg.split("=", 1) for arg in argv[1:])
    port = os.environ.get("PORT", "8080")
    url = f"http://127.0.0.1:{port}/chaos/{argv[0]}"
    if params:
        url += "?" + urlencode(params)
    request = urllib.request.Request(url, method="POST")  # noqa: S310 - fixed http://127.0.0.1
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
        print(response.read().decode().strip())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
