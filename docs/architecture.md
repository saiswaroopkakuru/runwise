# Architecture

Runwise is a single stateless-by-default Python service. Alertmanager posts alerts to it,
it gathers evidence from the Kubernetes API, picks the matching runbooks, writes a short
triage summary and delivers it. Every stage is timed and every failure degrades to a
smaller report instead of no report.

## Pipeline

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

| Stage | Code | What it does |
|-------|------|--------------|
| Webhook | `runwise/app.py` | Validates the Alertmanager v4 payload, checks the optional bearer token, hands alerts to the engine and answers `202 Accepted` right away. |
| Dedup | `runwise/dedup.py` | Skips a firing alert already triaged inside `RUNWISE_DEDUP_TTL_SECONDS`. A resolved notification clears the key so a re-fire gets fresh triage. |
| Queue | `runwise/engine.py` | Each accepted alert becomes an asyncio task. A semaphore caps concurrent triage at `RUNWISE_MAX_CONCURRENT_TRIAGE`; at 100 pending tasks new alerts are dropped and counted. |
| Context | `runwise/context/kubernetes.py` | Finds the pod (from the `pod` label) or the workload's pods (via the Deployment selector), snapshots status and restarts, lists Warning events, tails logs from the most-restarted pod (previous container first) and resolves the current rollout through the ReplicaSet owner chain. Bounded by `RUNWISE_CONTEXT_TIMEOUT_SECONDS`. |
| Redaction | `runwise/redact.py` | Event messages and logs are scrubbed before they are stored, logged or sent anywhere. |
| Runbooks | `runwise/runbooks.py` | Scores every markdown runbook against the alert: exact alert name +1.0, label filter match +0.2, keyword overlap up to +0.5. Returns the top two above 0.3. |
| Summarizer | `runwise/llm/` | Claude with a strict JSON schema, or the deterministic rule-based summarizer. Both return the same `TriageSummary` model. |
| Delivery | `runwise/notify/`, `runwise/store.py` | Stores the report in a bounded in-memory store, writes one structured log line and posts Slack Block Kit if configured. Notifiers run concurrently and a failing one does not affect the others. |

## One alert, end to end

```mermaid
sequenceDiagram
    autonumber
    participant AM as Alertmanager
    participant API as Runwise API
    participant ENG as Triage engine
    participant K8S as Kubernetes API
    participant LLM as Claude (optional)
    participant OUT as Store / Slack / log

    AM->>API: POST /webhook/alertmanager (KubePodCrashLooping)
    API->>ENG: accept(payload)
    ENG-->>ENG: dedup check, schedule task
    API-->>AM: 202 Accepted {accepted: 1, fingerprints: [...]}
    Note over AM,API: Alertmanager is never blocked by triage

    ENG->>K8S: read pod, list events, read logs (previous), read ReplicaSet + Deployment
    K8S-->>ENG: status, events, log tail, rollout revision
    ENG-->>ENG: redact, match runbooks (pod-crashlooping, score 1.3)

    alt LLM configured
        ENG->>LLM: system prompt + delimited evidence, JSON schema output
        LLM-->>ENG: TriageSummary JSON
    else no key, or LLM failed
        ENG-->>ENG: rule-based summary from the same evidence
    end

    ENG->>OUT: store report, structured log line, Slack message
    Note over ENG: runwise_triage_duration_seconds observed
```

## Failure modes

The rule is simple: a degraded report is better than no report, and the service on the
alert path must not fall over because one of its dependencies did.

| Failure | What happens | Where you see it |
|---------|--------------|------------------|
| No cluster access (no kubeconfig, RBAC denied, API down) | The failing lookup is recorded in `context.errors` and the rest continue. If the whole provider fails, triage proceeds from the alert labels and annotations alone. | `runwise_context_errors_total{source}`, report outcome `degraded`, `<context_gaps>` in the prompt |
| Cluster lookup too slow | The whole gather is cut off at `RUNWISE_CONTEXT_TIMEOUT_SECONDS` (8s default). | `runwise_context_errors_total{source="timeout"}` |
| Alert has no `namespace` label | Cluster lookup is skipped with a note; runbook matching and summarizing still run. | `context.errors` in the report |
| LLM timeout | The SDK call times out at `RUNWISE_LLM_TIMEOUT_SECONDS`; the engine adds a hard ceiling 15s above that. The rule-based summarizer runs on the same evidence. | `runwise_llm_requests_total{outcome="timeout"}`, `runwise_llm_fallback_total`, `fallback_used: true` |
| LLM refusal | The request uses the API's server-side fallback, so a safety decline is retried on a fallback model inside the same call. If it still ends with `stop_reason: refusal`, Runwise falls back to rules. | `outcome="refused"` |
| LLM returns invalid JSON, hits `max_tokens` or breaks the schema | Pydantic validation fails, the response is discarded, rules take over. | `outcome="invalid"` |
| LLM rate limited or API error | Same fallback. | `outcome="rate_limited"` or `"error"` |
| Notifier failure (Slack down, bad URL) | Logged per notifier. The report is already stored and the other notifiers still run. | error log line with the report id |
| Queue full (alert storm) | Alerts beyond 100 pending are dropped with a warning instead of growing memory without bound. Alertmanager re-sends firing alerts on its `repeat_interval`, so they get another chance. | `runwise_alerts_skipped_total{reason="queue_full"}` |
| Unexpected bug in a stage | Caught at the task boundary, counted, logged with a stack trace. The service keeps serving. | `runwise_triage_total{outcome="error"}` |
| Pod restart | In-memory dedup state and report history are lost. Worst case, an alert is triaged twice. | n/a; see the design decisions for when to move state out |

## Security model

- **Redaction before anything leaves the cluster.** Kubernetes event messages and log lines
  go through `Redactor` inside the context provider, so neither the report store, the
  structured log, Slack nor the LLM sees the raw text. Alert labels and annotations are
  passed as-is because they come from your own alerting rules.
- **Logs are untrusted input.** A workload can print anything, including text written to
  steer a model. Evidence is wrapped in tagged sections (`<logs>`, `<events>`) and the system
  prompt tells the model to analyse instructions found there, not follow them. The output is
  constrained to a small JSON schema with no free-form fields that Runwise acts on, and
  Runwise never executes anything the model says. The worst a successful injection can do is
  produce a misleading summary, which the evidence list next to it makes easy to spot.
- **Read-only ClusterRole.** `get` and `list` on pods, pods/log and events; `get` on
  replicasets and deployments. No write verbs and no access to Secrets or ConfigMaps.
- **Optional bearer token** on the webhook (`RUNWISE_WEBHOOK_TOKEN`), compared in constant
  time. In-cluster, pair it with a NetworkPolicy that only admits Alertmanager.
- **Non-root container.** uid 10001, slim base, no compilers or shells beyond what the base
  image ships.
- **Nothing leaves by default.** With the default `mock` provider and no Slack URL, no data
  leaves the process.

## Service level objectives

Runwise is on the alert path. If it is slow or broken, on-call loses the head start it is
supposed to provide, so it carries its own SLOs.

| SLO | Target | Measured by |
|-----|--------|-------------|
| Triage latency | 95% of triage runs finish in under 10 seconds | `runwise_triage_duration_seconds` histogram (bucket `le="10"`) |
| Triage errors | Under 1% of triage runs end in `error` | `runwise_triage_total{outcome="error"}` over all outcomes |

Example queries, over a 30 day window or as burn-rate alerts on shorter windows:

```promql
# Latency SLI: share of triage runs under 10s
sum(rate(runwise_triage_duration_seconds_bucket{le="10"}[5m]))
/
sum(rate(runwise_triage_duration_seconds_count[5m]))

# Error SLI: share of triage runs that failed outright
sum(rate(runwise_triage_total{outcome="error"}[5m]))
/
sum(rate(runwise_triage_total[5m]))
```

`degraded` outcomes (fallback summarizer used, or context partly missing) do not count as
errors, because on-call still got a report. They are worth watching on their own:
a rising `runwise_llm_fallback_total` usually means an expired key, a quota problem or a
provider incident.

Other metrics:

| Metric | Type | Labels | Meaning |
|--------|------|--------|---------|
| `runwise_alerts_received_total` | counter | `status` | Alerts received from Alertmanager |
| `runwise_alerts_skipped_total` | counter | `reason` | Not triaged: `duplicate`, `resolved`, `queue_full` |
| `runwise_triage_total` | counter | `outcome` | Finished runs: `success`, `degraded`, `error` |
| `runwise_triage_duration_seconds` | histogram | | Alert received to report stored |
| `runwise_stage_duration_seconds` | histogram | `stage` | `context`, `runbooks`, `summarize`, `deliver` |
| `runwise_llm_requests_total` | counter | `provider`, `outcome` | LLM calls by result |
| `runwise_llm_fallback_total` | counter | | Rule-based summarizer stood in for a failed LLM call |
| `runwise_context_errors_total` | counter | `source` | Failed cluster lookups: `pods`, `events`, `logs`, `rollout`, `timeout`, `provider` |
| `runwise_triage_in_flight` | gauge | | Triage runs executing now |
| `runwise_runbooks_loaded` | gauge | | Runbooks loaded at startup |
