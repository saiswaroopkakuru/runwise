# flaky-api

A tiny HTTP service that breaks on purpose, so the Runwise kind demo has real incidents to
triage. It uses only the Python standard library and exposes Prometheus metrics written by
hand, so there is nothing to install.

## Endpoints

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/` | JSON hello, subject to injected errors and latency |
| GET | `/healthz` | Liveness and readiness probe |
| GET | `/metrics` | `http_requests_total{route,code}`, `http_request_duration_seconds` histogram, chaos gauges, RSS |
| POST | `/chaos/errors?rate=0.3` | 30% of `GET /` requests return 500 |
| POST | `/chaos/latency?ms=800` | Adds 800 ms to every `GET /` |
| POST | `/chaos/leak?mb=20` | Allocates and keeps 20 MiB. Add `&interval=5` to keep leaking every 5 s until the container is OOMKilled |
| POST | `/chaos/crash` | Exits with status 1 right after answering |
| POST | `/chaos/reset` | Back to normal, frees leaked memory |

Set `FLAKY_CRASH_ON_START=1` to make it fail at startup with
`KeyError: 'PAYMENTS_API_URL'`, which is what a rollout that forgot a new setting looks like.
In Kubernetes that becomes a CrashLoopBackOff during a rollout.

Logs go to stdout. `FLAKY_LOG_LEVEL=DEBUG` logs every request.

## Run it locally

```bash
python demo/flaky-api/app.py            # listens on :8080 (PORT to change)
curl -s localhost:8080/
curl -s -X POST 'localhost:8080/chaos/errors?rate=0.5'
curl -s localhost:8080/metrics | grep http_requests_total
```

## In the kind demo

The repo `Makefile` builds this image, deploys it to the `demo` namespace (two replicas,
128Mi memory limit) with a load generator, and breaks it with `make break-errors`,
`make break-latency`, `make break-oom` and `make break-crash`. Chaos is triggered with
`chaos.py` through `kubectl exec`, once per pod, so every replica misbehaves:

```bash
kubectl -n demo exec <pod> -- python chaos.py errors rate=0.3
```
