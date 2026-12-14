# Runwise

Runwise takes Prometheus alerts from Alertmanager, looks at the Kubernetes cluster for
evidence, and writes a short triage report for whoever is on call: what broke, the likely
cause, the evidence, and the commands to run next.

[![CI](https://github.com/saiswaroopkakuru/runwise/actions/workflows/ci.yml/badge.svg)](https://github.com/saiswaroopkakuru/runwise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](pyproject.toml)

## Why I built it

When `KubePodCrashLooping` fires at 3am, the first 10 to 15 minutes are always the same:

```text
kubectl get pods            # how many replicas are affected?
kubectl describe pod ...    # exit code? OOMKilled? image pull?
kubectl logs --previous ... # what did it print before it died?
kubectl get events ...      # anything else going on?
kubectl rollout history ... # did someone just deploy?
# ...then find the runbook, if there is one
```

Runwise does those steps as soon as the alert arrives. It reads pod status, events, the
previous container's logs and the current rollout, finds the team's runbook for the alert,
and puts it all in one report. On-call starts from what is already known instead of an
empty terminal.

You don't need an API key. By default a rule-based summarizer writes the report. If you
turn on Claude, it reads the same evidence and writes the summary instead. If Claude is
slow, refuses, or returns something invalid, Runwise falls back to the rule-based report.

## Example report

This is the output for [`examples/alert-crashloop.json`](examples/alert-crashloop.json),
using the rule-based summarizer and the canned cluster data in
[`examples/static-context.json`](examples/static-context.json). It's the same setup as the
local quickstart below. Some fields are trimmed.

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
cause, quote the evidence and order the next steps safely. The report has the same shape
either way. It is also written to the log and, if configured, posted to Slack.

There's no demo recording yet. [docs/demo.md](docs/demo.md) walks through the kind demo
and explains how to record one.

## What it does

- Receives Alertmanager webhooks (payload v4). It replies `202` right away and does the
  triage in the background.
- Reads evidence from the cluster with read-only access: pod phase, readiness, restarts,
  last termination reason and exit code, Warning events, the previous container's logs,
  and the rollout revision and image (found by following the pod's ReplicaSet up to its
  Deployment).
- Matches runbooks. Runbooks are markdown files with YAML front matter, kept in git. The
  report lists which runbooks it used and how well each one matched.
- Summarizes with Claude (Anthropic SDK, output checked against a JSON schema) or with the
  rule-based summarizer, which needs nothing. The rule-based one also takes over when a
  Claude call times out, is refused, or returns invalid output.
- Removes secrets before anything is stored or sent: tokens, keys, passwords in connection
  strings, and email addresses are replaced with `[REDACTED]`.
- Keeps going when parts fail. No cluster access, a slow API, a failing LLM or a broken
  Slack webhook each make the report smaller, but you still get one.
- Exports Prometheus metrics for every step, and ships its own SLOs, a Grafana dashboard
  and JSON logs.
- Comes with a non-root Docker image, a Helm chart, a kind demo with kube-prometheus-stack,
  and Terraform for EKS.

## How it works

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

[docs/architecture.md](docs/architecture.md) has a sequence diagram, what happens when each
part fails, and the security model. [docs/design-decisions.md](docs/design-decisions.md)
explains why things are built the way they are.

## Getting started

### Run it locally (no API key, no cluster)

```bash
git clone https://github.com/saiswaroopkakuru/runwise.git && cd runwise
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

# Use canned cluster data so there is something to triage
RUNWISE_CONTEXT_PROVIDER=static \
RUNWISE_STATIC_CONTEXT_FILE=examples/static-context.json \
runwise --port 8080
```

In a second terminal, send an alert and look at the report:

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

To use Claude, run `pip install -e ".[anthropic]"` and set `RUNWISE_LLM_PROVIDER=anthropic`
and `ANTHROPIC_API_KEY`. To read a real cluster through your kubeconfig, run
`pip install -e ".[kubernetes]"` and set `RUNWISE_CONTEXT_PROVIDER=kubernetes`.

### Full demo on kind

This sets up a kind cluster with Prometheus, Alertmanager and Grafana
(kube-prometheus-stack), Runwise from the Helm chart, and a demo service you can break on
purpose:

```bash
make demo-up        # cluster, monitoring stack, Runwise, flaky-api
make break-crash    # or break-oom, break-errors, break-latency
make reports        # newest triage reports
make grafana        # dashboards, including Runwise's own SLOs
make fix
make demo-down
```

You need Docker, kind, kubectl and helm. Step-by-step instructions are in
[docs/demo.md](docs/demo.md).

### EKS with Terraform

[`deploy/terraform/eks`](deploy/terraform/eks) builds the same setup on AWS: a VPC, an EKS
cluster with one managed node group, kube-prometheus-stack, and Runwise from the Helm chart
with its ServiceMonitor and PrometheusRule turned on. AWS charges by the hour, so read the
cost notes in [its README](deploy/terraform/eks/README.md) and run `terraform destroy` when
you're done.

```bash
cd deploy/terraform/eks
cp terraform.tfvars.example terraform.tfvars      # region, tags, image
export TF_VAR_anthropic_api_key=...               # only if llm_provider = "anthropic"
terraform init
terraform plan -out tfplan
terraform apply tfplan
$(terraform output -raw kubeconfig_command)       # point kubectl at the cluster
```

### An existing cluster

Install the chart and send Alertmanager's alerts to it:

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

A full Alertmanager example is in
[`deploy/prometheus/alertmanager-runwise.yaml`](deploy/prometheus/alertmanager-runwise.yaml).

## Configuration

Everything is set with environment variables, and the defaults are safe.
[`.env.example`](.env.example) lists them with comments. In the Helm chart they map to the
`config.*` and `secrets.*` values.

| Variable | Default | Description |
|----------|---------|-------------|
| `RUNWISE_LLM_PROVIDER` | `mock` | `mock` (rule-based, no network) or `anthropic` |
| `RUNWISE_LLM_MODEL` | `claude-sonnet-5-5` | Claude model id when the provider is `anthropic` |
| `RUNWISE_LLM_TIMEOUT_SECONDS` | `30` | How long to wait for Claude before using the rule-based summary |
| `RUNWISE_LLM_MAX_OUTPUT_TOKENS` | `4000` | Output token limit for one summary |
| `ANTHROPIC_API_KEY` | | Read by the Anthropic SDK |
| `RUNWISE_CONTEXT_PROVIDER` | `none` | `none`, `kubernetes` or `static` |
| `RUNWISE_STATIC_CONTEXT_FILE` | | JSON file for the `static` provider |
| `RUNWISE_LOG_TAIL_LINES` | `80` | Log lines read from the affected pod |
| `RUNWISE_MAX_EVENTS` | `15` | Maximum Kubernetes events in a report |
| `RUNWISE_CONTEXT_TIMEOUT_SECONDS` | `8` | Time limit for the whole cluster lookup |
| `RUNWISE_RUNBOOK_DIR` | `runbooks` (`/app/runbooks` in the image) | Folder of markdown runbooks |
| `RUNWISE_RUNBOOK_BASE_URL` | | Base URL for runbook links in reports |
| `RUNWISE_MAX_CONCURRENT_TRIAGE` | `4` | How many triage runs can happen at once |
| `RUNWISE_DEDUP_TTL_SECONDS` | `900` | If the same alert fires again within this window, it is skipped |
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
| `POST /webhook/alertmanager` | Receives Alertmanager webhooks, returns `202` |
| `GET /api/reports?limit=20` | Newest triage reports |
| `GET /api/reports/{id}` | One report |
| `GET /healthz`, `GET /readyz` | Liveness and readiness |
| `GET /metrics` | Prometheus metrics |
| `GET /docs` | OpenAPI UI |

## Writing runbooks

Runbooks are markdown files in [`runbooks/`](runbooks) with YAML front matter. Runwise
scores each runbook against the alert: +1.0 for an exact alert name match, +0.2 if its
label filter matches, and up to +0.5 for matching keywords. The two best runbooks scoring
above 0.3 go to the summarizer.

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

When no LLM is configured, the bullets under `## Checks` become the report's next steps,
with `$NAMESPACE`, `$POD`, `$APP` and `$NODE` filled in from the alert labels. Write them as
commands someone can copy and paste.

The repo includes runbooks for crash loops, OOM kills, pods not ready, nodes not ready, HTTP
error rate, HTTP latency and PVCs filling up. All front matter fields are described in
[runbooks/README.md](runbooks/README.md). In Kubernetes, add your own through the chart's
`runbooks.extra` value.

## Monitoring Runwise

Runwise sits on the alert path, so it has its own SLOs:

| SLO | Target | Metric |
|-----|--------|--------|
| Triage latency | 95% of triage runs finish in under 10s | `runwise_triage_duration_seconds` |
| Triage errors | Under 1% of runs end in `error` | `runwise_triage_total{outcome="error"}` |

A run that used the fallback summarizer or only got part of the cluster data counts as
`degraded`, not `error`, because on-call still got a report.

| Metric | Type | What it tells you |
|--------|------|-------------------|
| `runwise_alerts_received_total{status}` | counter | Alerts received |
| `runwise_alerts_skipped_total{reason}` | counter | `duplicate`, `resolved`, `queue_full` |
| `runwise_triage_total{outcome}` | counter | `success`, `degraded`, `error` |
| `runwise_triage_duration_seconds` | histogram | Time from alert received to report stored |
| `runwise_stage_duration_seconds{stage}` | histogram | `context`, `runbooks`, `summarize`, `deliver` |
| `runwise_llm_requests_total{provider,outcome}` | counter | `ok`, `timeout`, `refused`, `invalid`, `rate_limited`, `error` |
| `runwise_llm_fallback_total` | counter | Times the rule-based summarizer replaced the LLM |
| `runwise_context_errors_total{source}` | counter | Failed cluster lookups by source |
| `runwise_triage_in_flight` | gauge | Triage runs happening now |
| `runwise_runbooks_loaded` | gauge | Runbooks loaded |

The Helm chart can install a ServiceMonitor and a PrometheusRule, and
[`deploy/grafana/runwise-dashboard.json`](deploy/grafana/runwise-dashboard.json) is a
ready-made dashboard. The PromQL for the SLOs is in
[docs/architecture.md](docs/architecture.md#service-level-objectives).

## Security

- By default nothing leaves the cluster. The default `mock` provider runs inside the
  process.
- Logs and event messages are cleaned before they are stored or sent. Runwise removes
  secret-looking key/value pairs, Authorization headers, AWS keys, JWTs, API keys,
  passwords in connection strings, and email addresses. Add your own patterns with
  `RUNWISE_EXTRA_REDACT_PATTERNS`.
- Logs are treated as untrusted. They go to the model in clearly marked sections, and the
  model is told to analyse any instructions inside them, not follow them. The model's output
  must match a schema and is never executed.
- Cluster access is read-only: `get`/`list` on pods, pods/log and events, and `get` on
  replicasets and deployments. No Secrets and no write permissions.
- The webhook can require a bearer token, compared in constant time.
- The container runs as a non-root user (uid 10001), and the chart sets a read-only root
  filesystem.

[SECURITY.md](SECURITY.md) lists exactly what is sent to Claude when it's turned on, and how
to report a vulnerability.

## Project layout

```text
runwise/
├── src/runwise/
│   ├── app.py              # FastAPI app: webhook, reports API, health, /metrics
│   ├── engine.py           # dedup -> context -> runbooks -> summarize -> deliver
│   ├── config.py           # settings from RUNWISE_* environment variables
│   ├── models.py           # Alertmanager payload, cluster context, triage report
│   ├── dedup.py            # skips repeat notifications within a time window
│   ├── store.py            # in-memory report store with a size limit
│   ├── redact.py           # removes secrets from logs and events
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

## Tests

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
mypy
pytest --cov=runwise
```

The tests cover:

- the webhook end to end
- dedup and how resolved alerts are handled
- the engine's fallback paths
- the Kubernetes context provider, against a fake API client
- the Anthropic provider, using the real SDK against a mocked HTTP transport, including
  refusals, rate limits and bad JSON
- redaction, runbook scoring and the rule-based summarizer

They don't need a network or a cluster. CI runs them on Python 3.11, 3.12 and 3.13 and
fails if coverage drops below 85%. CI also runs `helm lint` with kubeconform,
`terraform validate`, and a Docker build.

## Planned

- PagerDuty and Opsgenie as alert sources and report destinations
- Report history in Postgres and dedup in Redis, so Runwise can run more than one replica
- A "was this right?" button in Slack, to measure how good the triage is over time
- Evals on recorded incidents to compare prompts, models and the rule-based summarizer
- OpenTelemetry tracing across the pipeline steps
- Gathering context from more than one cluster
- More LLM providers behind the same `LLMProvider` interface

## License

[MIT](LICENSE) © 2026 Sai Swaroop Reddy Kakuru
