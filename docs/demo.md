# Demo: break a service on kind and watch Runwise triage it

This walkthrough runs the whole loop on your laptop: a kind cluster with
kube-prometheus-stack (Prometheus, Alertmanager, Grafana), Runwise installed from the Helm
chart, and `flaky-api`, a small demo service you can break on purpose. Alertmanager is
configured to send every alert to Runwise.

Everything here runs with the rule-based summarizer, so no API key is needed. To have Claude
write the summaries instead, upgrade the release with `config.llmProvider=anthropic` and your
key in `secrets.anthropicApiKey` (or an existing Secret via `secrets.existingSecret`).

## Prerequisites

- Docker
- [kind](https://kind.sigs.k8s.io/), `kubectl` and `helm` on your `PATH`
- About 4 GB of free memory for the cluster

## 1. Bring it up

```bash
make demo-up
```

Creates the kind cluster, installs kube-prometheus-stack with Alertmanager routed to Runwise,
builds the Runwise and `flaky-api` images and loads them into kind, installs the Runwise
chart with the Kubernetes context provider and read-only RBAC, and deploys `flaky-api` into
the `demo` namespace with its alert rules (`deploy/prometheus/demo-rules.yaml`).

Check that everything is running:

```bash
kubectl get pods -A | grep -E 'runwise|flaky-api|prometheus|alertmanager|grafana'
```

## 2. Break something

Pick one. Each target changes `flaky-api` so that a real alert fires through the normal
Prometheus to Alertmanager path. Alerts have a `for:` duration and Alertmanager waits
`group_wait` before the first notification, so expect a few minutes between breaking it and
the report appearing.

| Target | What it does to `flaky-api` | Alert that fires | Runbook Runwise should match |
|--------|-----------------------------|------------------|------------------------------|
| `make break-crash` | Makes it fail at startup the way a rollout that forgot a new setting does (`KeyError: 'PAYMENTS_API_URL'`) | `KubePodCrashLooping` | `pod-crashlooping` |
| `make break-oom` | Leaks memory until the container passes its 128Mi limit and is OOMKilled | `ContainerOOMKilled` | `container-oomkilled` |
| `make break-errors` | Makes a share of requests return 500 while the load generator runs | `HTTPErrorRateHigh` | `http-error-rate` |
| `make break-latency` | Adds latency to every request | `HTTPLatencyHigh` | `http-latency` |

Chaos is injected with `demo/flaky-api/chaos.py` (see
[demo/flaky-api/README.md](../demo/flaky-api/README.md)), so the alerts come from real metrics
and real pod state, not from hand-written payloads.

`break-crash` is the most interesting one to watch: the context provider finds the recent
rollout through the ReplicaSet owner chain, and the report points at it as the likely trigger.

## 3. Read the reports

```bash
make reports
```

Prints the newest triage reports from `GET /api/reports`. Each one has the headline,
probable cause with a confidence level, the evidence it was based on (pod status, restarts,
Warning events, the last error log line, the rollout), next steps taken from the matched
runbook, and which summarizer produced it.

The same report is written as one structured JSON log line:

```bash
kubectl -n runwise logs deploy/runwise | grep 'triage report'
```

## 4. Look at the dashboards

```bash
make grafana
```

Port-forwards Grafana and prints the URL and login. The Runwise dashboard
(`deploy/grafana/runwise-dashboard.json`) shows alerts received and skipped, triage outcomes,
the triage latency SLO, per-stage latency, LLM outcomes and fallbacks.

## 5. Fix it and clean up

```bash
make fix        # restore flaky-api to its healthy configuration
make demo-down  # delete the kind cluster
```

After `make fix`, the alert resolves. Resolved notifications clear Runwise's dedup entry,
so if you break the same thing again it is triaged fresh instead of being treated as a
duplicate.

## Recording the GIF

`docs/img/demo.gif` (embedded at the top of the README) is a placeholder until a recording is
added. To record one:

- With [vhs](https://github.com/charmbracelet/vhs): write a short `demo.tape` that runs
  `make break-crash`, waits, then `make reports`, and render it with `vhs demo.tape`.
- With [asciinema](https://asciinema.org/) and [agg](https://github.com/asciinema/agg):
  `asciinema rec demo.cast`, run the steps above, then `agg demo.cast docs/img/demo.gif`.

Keep it under about 30 seconds: one break, one report.
