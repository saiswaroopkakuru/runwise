# Runwise

**AI-assisted incident triage for Kubernetes.** Alertmanager webhook in, evidence-backed
triage report out, in seconds, with the right runbook steps attached.

[![CI](https://github.com/saiswaroopkakuru/runwise/actions/workflows/ci.yml/badge.svg)](https://github.com/saiswaroopkakuru/runwise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](pyproject.toml)

---

## Why

It is 3am and `KubePodCrashLooping` fires for `checkout`. Before anyone can think about the
problem, the first 10 to 15 minutes go to the same routine every time:

```text
kubectl get pods            # how many replicas are affected?
kubectl describe pod ...    # exit code? OOMKilled? image pull?
kubectl logs --previous ... # what did it print before it died?
kubectl get events ...      # anything else going on?
kubectl rollout history ... # did someone just deploy?
# ...then find the runbook, if there is one
```

Runwise does that first pass the moment the alert fires. It reads the pod status, events,
the previous container's logs and the current rollout from the Kubernetes API, picks the
team's runbook for that alert, and hands on-call a short report: what is broken, the most
likely cause with a confidence level, the evidence behind it, and the next steps to run.
On-call starts at "here is what we know" instead of a blank terminal.

It works with no API key (a deterministic rule-based summarizer), and with Claude when you
want a model to read the stack trace for you. If the model is slow, refuses or returns
garbage, you still get the rule-based report.

## Demo

![Runwise demo: break a service on kind, get a triage report](docs/img/demo.gif)

> `docs/img/demo.gif` is a placeholder until a recording is added. See
> [docs/demo.md](docs/demo.md) for the kind walkthrough and how to record it.

### A real report

This is the output for [`examples/alert-crashloop.json`](examples/alert-crashloop.json) with
the rule-based summarizer and canned cluster context from
[`examples/static-context.json`](examples/static-context.json), the same setup as the Tier 1
quickstart below (trimmed to the main fields):

```json
{
  "alert_name": "KubePodCrashLooping",
  "severity": "critical",
  "namespace": "shop",
  "summary": {
    "headline": "KubePodCrashLooping on shop/checkout-7d9f8b6c5-x2k4q: Pod is crash looping.",
    "probable_cause": "Pod checkout-7d9f8b6c5-x2k4q is crashing on start with exit code 1; the container logs show why",
    "confidence": "medium",
    "evidence": [
      "checkout-7d9f8b6c5-x2k4q: CrashLoopBackOff, 14 restarts",
      "event BackOff x41 on Pod/checkout-7d9f8b6c5-x2k4q: Back-off restarting failed container checkout",
      "log: KeyError: 'PAYMENTS_API_URL'"
    ],
    "next_steps": [
      "`kubectl -n shop get pods -l app=checkout -o wide` to see how many replicas are affected",
      "`kubectl -n shop logs checkout-7d9f8b6c5-x2k4q --previous --tail=100` for the crash reason of the last run",
      "`kubectl -n shop describe pod checkout-7d9f8b6c5-x2k4q` and read Last State, Exit Code and Events",
      "`kubectl -n shop rollout history deploy/checkout` to see if a deploy just happened",
      "Check whether a dependency (database, config, secret) changed at the same time"
    ],
    "escalate": true
  },
  "runbooks": [
    { "id": "pod-crashlooping", "title": "Pod is crash looping", "score": 1.3, "url": null }
  ],
  "provider": "rule-based",
  "fallback_used": false
}
```

With `RUNWISE_LLM_PROVIDER=anthropic`, Claude gets the same evidence (including the
`KeyError: 'PAYMENTS_API_URL'` log line) and the matched runbook, and is asked to name the
cause, cite the evidence and order safe next steps. Either way the report has the same shape, and it is also posted to Slack and
written as a structured log line.

## Features

- **Alertmanager-native.** Point a `webhook_configs` receiver at Runwise. It accepts the v4
  payload, answers `202` immediately and triages in the background.
- **Real cluster evidence.** Pod phase, readiness, restarts, last termination reason and exit
  code, Warning events, the previous container's logs, and the rollout revision and image
  found through the ReplicaSet owner chain. Read-only RBAC.
- **Runbook matching.** Markdown runbooks with YAML front matter, kept in git. Each report
  links the runbooks it used and their match scores.
- **Claude or no key at all.** Claude through the official Anthropic SDK with JSON-schema
  structured output, or a deterministic rule-based summarizer that needs nothing. The rule
  engine is also the automatic fallback on timeout, refusal or invalid output.
- **Redaction first.** Secrets, tokens, credentials in connection strings and email
  addresses are scrubbed from logs and events before anything is stored or sent.
- **Built to degrade.** No cluster access, a slow API, a failing LLM or a broken Slack
  webhook each shrink the report instead of dropping it.
- **Observable.** Prometheus metrics for every stage, its own SLOs, a Grafana dashboard and
  JSON logs.
- **Deployable.** Multi-stage non-root Docker image, Helm chart, a kind demo with
  kube-prometheus-stack, and Terraform for EKS.

## Architecture

```mermaid
flowchart LR
    AM[Prometheus Alertmanager] -->|POST /webhook/alertmanager| WH[Webhook<br/>FastAPI, returns 202]
    WH --> DD{Dedup<br/>TTL window}
    DD -->|duplicate / resolved / queue full| SKIP[(skipped,<br/>counted in metrics)]
    DD -->|new alert| Q[Background task<br/>bounded by semaphore]

    subgraph TRIAGE[Triage engine]
        direction LR
        Q --> CTX[Context gather]
        CTX --> RB[Runbook match<br/>front matter scoring]
        RB --> SUM{Summarizer}
        SUM -->|RUNWISE_LLM_PROVIDER=anthropic| LLM[Claude<br/>Anthropic SDK, JSON schema]
        SUM -->|default, or LLM failed| RULE[Rule-based summarizer]
    end

    CTX <-->|read-only: pods, events,<br/>logs, ReplicaSets, Deployments| K8S[(Kubernetes API)]
    CTX --> RED[Redactor]
    RED --> CTX

    LLM --> REP[Triage report]
    RULE --> REP
    REP --> STORE[(Report store<br/>GET /api/reports)]
    REP --> SLACK[Slack webhook]
    REP --> LOG[Structured JSON log]

    PROM[Prometheus] -.->|scrapes /metrics| WH
```

More detail, including a sequence diagram, every failure mode and how it degrades, and the
security model, is in [docs/architecture.md](docs/architecture.md). The reasoning behind the
main choices is in [docs/design-decisions.md](docs/design-decisions.md).

## Quickstart

### Tier 1: local in 60 seconds (no key, no cluster)

```bash
git clone https://github.com/saiswaroopkakuru/runwise.git && cd runwise
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

# Serve canned cluster context so there is evidence to triage
RUNWISE_CONTEXT_PROVIDER=static \
RUNWISE_STATIC_CONTEXT_FILE=examples/static-context.json \
runwise --port 8080
```

In a second terminal, send an alert and print the report:

```bash
scripts/send-alert.sh examples/alert-crashloop.json
scripts/send-alert.sh examples/alert-oomkilled.json
curl -s localhost:8080/api/reports | jq '.[0].summary'
curl -s localhost:8080/metrics | grep '^runwise_'
```

Or with Docker:

```bash
docker build -t runwise .
docker run --rm -p 8080:8080 \
  -v "$PWD/examples:/examples:ro" \
  -e RUNWISE_CONTEXT_PROVIDER=static \
  -e RUNWISE_STATIC_CONTEXT_FILE=/examples/static-context.json \
  runwise
```

To use Claude, `pip install -e ".[anthropic]"` and set `RUNWISE_LLM_PROVIDER=anthropic` and
`ANTHROPIC_API_KEY`. To read a real cluster through your kubeconfig,
`pip install -e ".[kubernetes]"` and set `RUNWISE_CONTEXT_PROVIDER=kubernetes`.

### Tier 2: full demo on kind

A kind cluster with Prometheus, Alertmanager and Grafana (kube-prometheus-stack), Runwise
from the Helm chart, and a demo service you can break on purpose:

```bash
make demo-up        # cluster, monitoring stack, Runwise, flaky-api
make break-crash    # or break-oom, break-errors, break-latency
make reports        # newest triage reports
make grafana        # dashboards, including Runwise's own SLOs
make fix
make demo-down
```

Needs Docker, kind, kubectl and helm. The full walkthrough is in [docs/demo.md](docs/demo.md).

### Tier 3: EKS with Terraform

[`deploy/terraform/eks`](deploy/terraform/eks) stands up the same setup on AWS: a VPC, an EKS
cluster with one managed node group, kube-prometheus-stack, and Runwise from the Helm chart
with its ServiceMonitor and PrometheusRule enabled. It bills by the hour, so read the cost
notes in [its README](deploy/terraform/eks/README.md) and `terraform destroy` when done.

```bash
cd deploy/terraform/eks
cp terraform.tfvars.example terraform.tfvars      # region, tags, image
export TF_VAR_anthropic_api_key=...               # only if llm_provider = "anthropic"
terraform init
terraform plan -out tfplan
terraform apply tfplan
$(terraform output -raw kubeconfig_command)       # point kubectl at the cluster
```

On an existing cluster, install the chart directly and route Alertmanager to it:

```bash
helm install runwise deploy/helm/runwise \
  --namespace runwise --create-namespace \
  --set config.llmProvider=anthropic \
  --set secrets.existingSecret=runwise-secrets   # holds ANTHROPIC_API_KEY, RUNWISE_SLACK_WEBHOOK_URL, RUNWISE_WEBHOOK_TOKEN
```

```yaml
# Alertmanager
receivers:
  - name: runwise
    webhook_configs:
      - url: http://runwise.runwise.svc:8080/webhook/alertmanager
        send_resolved: true
        http_config:
          authorization:
            credentials_file: /etc/alertmanager/secrets/runwise-webhook-token/token
```

A complete Alertmanager example is in
[`deploy/prometheus/alertmanager-runwise.yaml`](deploy/prometheus/alertmanager-runwise.yaml).

## Configuration

All settings are environment variables with safe defaults. A commented template is in
[`.env.example`](.env.example). In the Helm chart they map to `config.*` and `secrets.*`
values.

| Variable | Default | Description |
|----------|---------|-------------|
| `RUNWISE_LLM_PROVIDER` | `mock` | `mock` (rule-based, no network) or `anthropic` |
| `RUNWISE_LLM_MODEL` | `claude-sonnet-5-5` | Claude model id when the provider is `anthropic` |
| `RUNWISE_LLM_TIMEOUT_SECONDS` | `30` | Per-request LLM timeout before falling back to rules |
| `RUNWISE_LLM_MAX_OUTPUT_TOKENS` | `4000` | Output token cap for one summary |
| `ANTHROPIC_API_KEY` | | Read by the Anthropic SDK |
| `RUNWISE_CONTEXT_PROVIDER` | `none` | `none`, `kubernetes` or `static` |
| `RUNWISE_STATIC_CONTEXT_FILE` | | JSON file for the `static` provider |
| `RUNWISE_LOG_TAIL_LINES` | `80` | Log lines tailed from the affected pod |
| `RUNWISE_MAX_EVENTS` | `15` | Most Kubernetes events included |
| `RUNWISE_CONTEXT_TIMEOUT_SECONDS` | `8` | Budget for the whole cluster lookup |
| `RUNWISE_RUNBOOK_DIR` | `runbooks` (`/app/runbooks` in the image) | Directory of markdown runbooks |
| `RUNWISE_RUNBOOK_BASE_URL` | | Base URL for runbook links in reports |
| `RUNWISE_MAX_CONCURRENT_TRIAGE` | `4` | Triage runs executing at once |
| `RUNWISE_DEDUP_TTL_SECONDS` | `900` | Window in which a repeat of the same firing alert is skipped |
| `RUNWISE_REPORT_HISTORY` | `200` | Reports kept in memory for the API |
| `RUNWISE_TRIAGE_RESOLVED` | `false` | Also triage resolved notifications |
| `RUNWISE_SLACK_WEBHOOK_URL` | | Slack incoming webhook for reports |
| `RUNWISE_WEBHOOK_TOKEN` | | Require `Authorization: Bearer <token>` on the webhook |
| `RUNWISE_LOG_LEVEL` | `INFO` | Log level |
| `RUNWISE_EXTRA_REDACT_PATTERNS` | | Extra redaction regexes, separated by `;;` |
| `RUNWISE_HOST` / `RUNWISE_PORT` | `0.0.0.0` / `8080` | Bind address and port |

### API

| Endpoint | Purpose |
|----------|---------|
| `POST /webhook/alertmanager` | Alertmanager webhook receiver, returns `202` |
| `GET /api/reports?limit=20` | Newest triage reports |
| `GET /api/reports/{id}` | One report |
| `GET /healthz`, `GET /readyz` | Liveness and readiness |
| `GET /metrics` | Prometheus metrics |
| `GET /docs` | OpenAPI UI |

## Writing runbooks

Runbooks are markdown files in [`runbooks/`](runbooks) with YAML front matter. Runwise scores
each one against the alert (exact alert name +1.0, label filter match +0.2, keyword overlap up
to +0.5) and passes the top two above 0.3 to the summarizer. In `## Checks` bullets, `$NAMESPACE`, `$POD`, `$APP` and `$NODE` are filled in from the alert labels when the rule-based summarizer turns them into next steps.

```markdown
---
id: pod-crashlooping
title: Pod is crash looping
alerts: [KubePodCrashLooping]
labels: {team: payments}          # optional: all must match, or the runbook is skipped
keywords: [crash, crashloop, backoff, restart]
---
## Checks
- `kubectl -n $NAMESPACE logs $POD --previous --tail=100` for the crash reason
- `kubectl -n $NAMESPACE rollout history deploy/$APP` to see if a deploy just happened

## Mitigation
- If a rollout started the crashes: `kubectl -n $NAMESPACE rollout undo deploy/$APP`
```

The `## Checks` bullets become the report's next steps when no LLM is configured, so write
them as commands someone can paste. The repo ships runbooks for crash loops, OOM kills, pods
not ready, nodes not ready, HTTP error rate, HTTP latency and PVCs filling up. Field reference:
[runbooks/README.md](runbooks/README.md). In Kubernetes, add your own through the chart's
`runbooks.extra` values.

## Observability

Runwise is on the alert path, so it has its own SLOs:

| SLO | Target | Metric |
|-----|--------|--------|
| Triage latency | 95% of triage runs finish in under 10s | `runwise_triage_duration_seconds` |
| Triage errors | Under 1% of runs end in `error` | `runwise_triage_total{outcome="error"}` |

A run that used the fallback summarizer or had partial context counts as `degraded`, not as
an error, because on-call still got a report.

| Metric | Type | What it tells you |
|--------|------|-------------------|
| `runwise_alerts_received_total{status}` | counter | Alerts in |
| `runwise_alerts_skipped_total{reason}` | counter | `duplicate`, `resolved`, `queue_full` |
| `runwise_triage_total{outcome}` | counter | `success`, `degraded`, `error` |
| `runwise_triage_duration_seconds` | histogram | Alert received to report stored |
| `runwise_stage_duration_seconds{stage}` | histogram | `context`, `runbooks`, `summarize`, `deliver` |
| `runwise_llm_requests_total{provider,outcome}` | counter | `ok`, `timeout`, `refused`, `invalid`, `rate_limited`, `error` |
| `runwise_llm_fallback_total` | counter | Rule-based summarizer stood in for the LLM |
| `runwise_context_errors_total{source}` | counter | Failed cluster lookups by source |
| `runwise_triage_in_flight` | gauge | Runs executing now |
| `runwise_runbooks_loaded` | gauge | Runbooks loaded |

The Helm chart can ship a ServiceMonitor and PrometheusRule, and
[`deploy/grafana/runwise-dashboard.json`](deploy/grafana/runwise-dashboard.json) is a ready
dashboard. PromQL for the SLIs is in [docs/architecture.md](docs/architecture.md#service-level-objectives).

## Security

- **Nothing leaves the cluster by default.** The default `mock` provider runs in-process.
- **Redaction before anything is stored or sent.** Logs and event messages are scrubbed of
  secret-looking key/value pairs, Authorization headers, AWS keys, JWTs, API keys, credentials
  in connection strings and email addresses. Add patterns with
  `RUNWISE_EXTRA_REDACT_PATTERNS`.
- **Logs are treated as untrusted.** They are passed to the model in delimited sections with
  an instruction to analyse, not obey, any instructions inside them. Output is schema
  constrained and never executed.
- **Read-only RBAC.** `get`/`list` on pods, pods/log and events, `get` on replicasets and
  deployments. No Secrets, no write verbs.
- **Optional bearer token** on the webhook, compared in constant time.
- **Non-root container** (uid 10001), read-only root filesystem in the chart.

What exactly is sent when Claude is enabled, and how to report a vulnerability:
[SECURITY.md](SECURITY.md).

## Project layout

```text
runwise/
├── src/runwise/
│   ├── app.py              # FastAPI app: webhook, reports API, health, /metrics
│   ├── engine.py           # dedup -> context -> runbooks -> summarize -> deliver
│   ├── config.py           # settings from RUNWISE_* environment variables
│   ├── models.py           # Alertmanager payload, cluster context, triage report
│   ├── dedup.py            # TTL dedup of repeat notifications
│   ├── store.py            # bounded in-memory report store
│   ├── redact.py           # secret scrubbing for logs and events
│   ├── runbooks.py         # front matter parsing and scoring
│   ├── metrics.py          # Prometheus metrics
│   ├── context/            # kubernetes (read-only API), static (JSON), none
│   ├── llm/                # Anthropic provider, rule-based summarizer, prompt + schema
│   └── notify/             # structured log, Slack Block Kit
├── runbooks/               # markdown runbooks with YAML front matter
├── tests/                  # pytest suite
├── examples/               # sample Alertmanager payloads and static context
├── scripts/send-alert.sh   # post a payload and print the report
├── deploy/
│   ├── helm/runwise/       # Helm chart
│   ├── kind/               # local cluster config and monitoring stack values
│   ├── prometheus/         # demo alert rules, Alertmanager routing
│   ├── grafana/            # Runwise dashboard
│   └── terraform/eks/      # EKS cluster
├── demo/                   # flaky-api, the service you break in the demo
├── docs/                   # architecture, design decisions, demo
├── Dockerfile
└── Makefile
```

## Testing

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
mypy
pytest --cov=runwise
```

The suite covers the webhook end to end, dedup and resolved handling, the engine's fallback
paths, the Kubernetes context provider against a faked API client, the Anthropic provider
(the real SDK against a mocked HTTP transport) including refusals, rate limits and bad JSON, redaction, runbook scoring and the rule-based
summarizer. No network or cluster is needed. CI runs it on Python 3.11, 3.12 and 3.13 with a
coverage floor of 85%, and also runs `helm lint` with kubeconform, `terraform validate` and a
Docker build.

## Roadmap

- PagerDuty and Opsgenie as alert sources and report destinations
- Postgres-backed report history, Redis-backed dedup for multiple replicas
- Slack interactive feedback ("was this right?") to score triage quality over time
- Evals on recorded incidents to compare prompts, models and the rule engine
- OpenTelemetry tracing across pipeline stages
- Multi-cluster context gathering
- More LLM providers behind the same `LLMProvider` interface
- Suggested remediation (rollback, scale, restart) executed only behind human approval

## License

[MIT](LICENSE) © 2026 Sai Swaroop Reddy Kakuru
