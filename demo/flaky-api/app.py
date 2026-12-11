"""flaky-api: a tiny HTTP service that breaks on purpose.

It exists to give Runwise something real to triage in the kind demo. Standard library only,
so the image stays small and there is nothing to install.

Endpoints
  GET  /                         JSON hello (subject to injected errors and latency)
  GET  /healthz                  liveness/readiness
  GET  /metrics                  Prometheus text format
  POST /chaos/errors?rate=0.3    share of GET / requests that return 500
  POST /chaos/latency?ms=800     extra latency added to GET /
  POST /chaos/leak?mb=20         allocate and keep memory; add &interval=5 to keep leaking
                                 every 5 seconds until the container is OOMKilled
  POST /chaos/crash              exit(1) right after answering
  POST /chaos/reset              back to normal (frees leaked memory)

Environment
  PORT                  listen port (default 8080)
  FLAKY_LOG_LEVEL       DEBUG logs every request (default INFO)
  FLAKY_CRASH_ON_START  "1" fails at startup with a missing-config KeyError, like a bad rollout
"""

from __future__ import annotations

import json
import logging
import os
import random
import socket
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

VERSION = "0.1.0"
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
# Routes kept out of the request metrics: probes and scrapes would dilute the SLIs.
UNINSTRUMENTED = {"/healthz", "/metrics"}
MiB = 1024 * 1024

log = logging.getLogger("flaky-api")


class Histogram:
    """A Prometheus-style cumulative histogram for one label set."""

    def __init__(self) -> None:
        self.counts = [0] * len(BUCKETS)
        self.total = 0
        self.sum = 0.0

    def observe(self, value: float) -> None:
        for i, bound in enumerate(BUCKETS):
            if value <= bound:
                self.counts[i] += 1
        self.total += 1
        self.sum += value


class State:
    """Chaos settings and metrics, shared by all request threads."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.started = time.time()
        self.error_rate = 0.0
        self.latency_ms = 0
        self.leaked: list[bytes] = []
        self.leak_stop: threading.Event | None = None
        self.requests: dict[tuple[str, str], int] = {}
        self.durations: dict[str, Histogram] = {}

    def record(self, route: str, code: int, seconds: float) -> None:
        with self.lock:
            key = (route, str(code))
            self.requests[key] = self.requests.get(key, 0) + 1
            self.durations.setdefault(route, Histogram()).observe(seconds)

    def leak(self, mb: int) -> int:
        # bytes * n writes every page, so the memory really becomes resident.
        chunk = b"\xa5" * (mb * MiB)
        with self.lock:
            self.leaked.append(chunk)
            return self.leaked_bytes()

    def leaked_bytes(self) -> int:
        return sum(len(c) for c in self.leaked)

    def start_leaking(self, mb: int, interval: float) -> None:
        self.stop_leaking()
        stop = threading.Event()
        self.leak_stop = stop

        def run() -> None:
            while not stop.wait(interval):
                total = self.leak(mb)
                log.warning("memory pressure: holding %d MiB of cache", total // MiB)

        threading.Thread(target=run, name="leaker", daemon=True).start()

    def stop_leaking(self) -> None:
        if self.leak_stop is not None:
            self.leak_stop.set()
            self.leak_stop = None

    def reset(self) -> None:
        self.stop_leaking()
        with self.lock:
            self.error_rate = 0.0
            self.latency_ms = 0
            self.leaked.clear()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "error_rate": self.error_rate,
                "latency_ms": self.latency_ms,
                "leaked_mb": self.leaked_bytes() // MiB,
                "leaking": self.leak_stop is not None,
            }


STATE = State()


def resident_memory_bytes() -> int:
    """RSS from /proc (Linux); 0 elsewhere."""
    try:
        with open("/proc/self/statm", encoding="ascii") as fh:
            pages = int(fh.read().split()[1])
    except (OSError, IndexError, ValueError):
        return 0
    return pages * os.sysconf("SC_PAGE_SIZE")


def render_metrics(state: State) -> str:
    lines = [
        "# HELP http_requests_total HTTP requests handled, by route and status code.",
        "# TYPE http_requests_total counter",
    ]
    with state.lock:
        for (route, code), count in sorted(state.requests.items()):
            lines.append(f'http_requests_total{{route="{route}",code="{code}"}} {count}')
        lines += [
            "# HELP http_request_duration_seconds HTTP request latency, by route.",
            "# TYPE http_request_duration_seconds histogram",
        ]
        for route, hist in sorted(state.durations.items()):
            for bound, count in zip(BUCKETS, hist.counts, strict=True):
                lines.append(
                    f'http_request_duration_seconds_bucket{{route="{route}",le="{bound}"}} {count}'
                )
            lines.append(
                f'http_request_duration_seconds_bucket{{route="{route}",le="+Inf"}} {hist.total}'
            )
            lines.append(f'http_request_duration_seconds_sum{{route="{route}"}} {hist.sum:.6f}')
            lines.append(f'http_request_duration_seconds_count{{route="{route}"}} {hist.total}')
        error_rate, latency_ms, leaked = state.error_rate, state.latency_ms, state.leaked_bytes()
    lines += [
        "# HELP flaky_chaos_error_rate Injected share of failing requests.",
        "# TYPE flaky_chaos_error_rate gauge",
        f"flaky_chaos_error_rate {error_rate}",
        "# HELP flaky_chaos_latency_seconds Injected extra latency.",
        "# TYPE flaky_chaos_latency_seconds gauge",
        f"flaky_chaos_latency_seconds {latency_ms / 1000}",
        "# HELP flaky_leaked_bytes Memory deliberately held by the leak chaos.",
        "# TYPE flaky_leaked_bytes gauge",
        f"flaky_leaked_bytes {leaked}",
        "# HELP process_resident_memory_bytes Resident memory size in bytes.",
        "# TYPE process_resident_memory_bytes gauge",
        f"process_resident_memory_bytes {resident_memory_bytes()}",
        "# HELP process_start_time_seconds Start time of the process since unix epoch.",
        "# TYPE process_start_time_seconds gauge",
        f"process_start_time_seconds {state.started:.3f}",
    ]
    return "\n".join(lines) + "\n"


def _number(query: dict[str, list[str]], name: str, default: float) -> float:
    raw = query.get(name, [str(default)])[0]
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


class Handler(BaseHTTPRequestHandler):
    server_version = f"flaky-api/{VERSION}"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------------------------

    def _send(self, code: int, body: str, content_type: str = "application/json") -> None:
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self._code = int(code)

    def _json(self, code: int, payload: dict[str, Any]) -> None:
        self._send(code, json.dumps(payload) + "\n")

    def log_message(self, format: str, *args: Any) -> None:
        # Replaced by the structured line in _handle().
        return

    def _handle(self, method: str) -> None:
        start = time.perf_counter()
        parts = urlsplit(self.path)
        route, query = parts.path, parse_qs(parts.query)
        self._code = HTTPStatus.INTERNAL_SERVER_ERROR.value
        try:
            if method == "GET":
                self._get(route)
            else:
                self._post(route, query)
        except ValueError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:
            log.exception("unhandled error on %s %s", method, route)
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal error"})
        elapsed = time.perf_counter() - start
        if route not in UNINSTRUMENTED:
            label = route if route == "/" or route.startswith("/chaos/") else "other"
            STATE.record(label, self._code, elapsed)
        level = logging.ERROR if self._code >= 500 else logging.DEBUG
        log.log(level, "%s %s %d %.1fms", method, self.path, self._code, elapsed * 1000)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    # -- routes -----------------------------------------------------------------------------

    def _get(self, route: str) -> None:
        if route == "/":
            self._index()
        elif route == "/healthz":
            self._json(HTTPStatus.OK, {"status": "ok"})
        elif route == "/metrics":
            self._send(HTTPStatus.OK, render_metrics(STATE), "text/plain; version=0.0.4")
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _index(self) -> None:
        with STATE.lock:
            error_rate, latency_ms = STATE.error_rate, STATE.latency_ms
        if latency_ms:
            time.sleep(latency_ms / 1000)
        if error_rate and random.random() < error_rate:
            log.error("upstream call failed: connection reset by peer (orders-db:5432)")
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "upstream unavailable"})
            return
        self._json(
            HTTPStatus.OK,
            {"service": "flaky-api", "version": VERSION, "pod": socket.gethostname()},
        )

    def _post(self, route: str, query: dict[str, list[str]]) -> None:
        if route == "/chaos/errors":
            rate = _number(query, "rate", 0.3)
            if not 0 <= rate <= 1:
                raise ValueError("rate must be between 0 and 1")
            with STATE.lock:
                STATE.error_rate = rate
            log.warning("chaos: failing %.0f%% of requests", rate * 100)
        elif route == "/chaos/latency":
            ms = int(_number(query, "ms", 800))
            if not 0 <= ms <= 30_000:
                raise ValueError("ms must be between 0 and 30000")
            with STATE.lock:
                STATE.latency_ms = ms
            log.warning("chaos: adding %d ms of latency", ms)
        elif route == "/chaos/leak":
            mb = int(_number(query, "mb", 20))
            interval = _number(query, "interval", 0)
            if not 1 <= mb <= 1024:
                raise ValueError("mb must be between 1 and 1024")
            total = STATE.leak(mb)
            log.warning("chaos: holding %d MiB of cache", total // MiB)
            if interval > 0:
                STATE.start_leaking(mb, interval)
                log.warning("chaos: leaking %d MiB every %.1fs", mb, interval)
        elif route == "/chaos/crash":
            log.critical("chaos: crash requested, exiting with status 1")
            self._json(HTTPStatus.OK, {"crashing": True})
            # Exit after the response is flushed, without running cleanup: like a real crash.
            threading.Timer(0.2, os._exit, args=(1,)).start()
            return
        elif route == "/chaos/reset":
            STATE.reset()
            log.warning("chaos: reset, behaving normally again")
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        self._json(HTTPStatus.OK, STATE.snapshot())


def load_config() -> dict[str, str]:
    """Read settings. FLAKY_CRASH_ON_START simulates a release that needs a new env var."""
    config = {"port": os.environ.get("PORT", "8080")}
    if os.environ.get("FLAKY_CRASH_ON_START") == "1":
        required = ("PAYMENTS_API_URL",)
        settings: dict[str, str] = {}  # the new release forgot to ship this setting
        for name in required:
            config[name.lower()] = settings[name]  # raises KeyError
    return config


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("FLAKY_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    log.info("starting flaky-api v%s", VERSION)
    try:
        config = load_config()
    except KeyError as exc:
        log.exception("fatal: missing required setting KeyError: %s", exc)
        sys.exit(1)
    port = int(config["port"])
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    log.info("listening on :%d", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
