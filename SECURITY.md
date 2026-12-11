# Security

Runwise sits on the alert path and reads from your cluster, so it is built to be
conservative about what it can touch and what leaves the cluster.

## What data leaves the cluster

- **With `RUNWISE_LLM_PROVIDER=mock` (the default): nothing.** The rule-based summarizer
  runs in-process.
- **With `RUNWISE_LLM_PROVIDER=anthropic`:** one request per triaged alert to the Anthropic
  API containing the alert labels and annotations, pod status, recent Kubernetes events,
  a tail of container logs (80 lines by default), rollout metadata and the excerpts of the
  matched runbooks.
- **With `RUNWISE_SLACK_WEBHOOK_URL` set:** the finished report (headline, cause, evidence,
  next steps) is posted to that Slack webhook.

## Controls

- **Redaction.** Event messages and log lines pass through `runwise.redact.Redactor` before
  they are stored or sent anywhere. It removes secret-looking key/value pairs, Authorization
  headers, AWS access key ids, JWTs, common provider API keys, credentials inside connection
  strings and email addresses. Add your own patterns with `RUNWISE_EXTRA_REDACT_PATTERNS`.
  Regex redaction is best effort; see `docs/design-decisions.md` for its limits.
- **Prompt injection.** Logs and events are passed to the model inside delimited sections
  and the system prompt tells it to treat them as untrusted data. The output is constrained
  to a JSON schema and validated; anything else falls back to the rule-based summarizer.
  Runwise never executes model output.
- **Read-only RBAC.** The Helm chart's ClusterRole grants `get`/`list` on pods, pods/log
  and events, and `get` on replicasets and deployments. No write verbs, no Secrets.
- **Webhook auth.** Set `RUNWISE_WEBHOOK_TOKEN` to require a bearer token on
  `/webhook/alertmanager`. Comparison is constant time.
- **Container.** Runs as non-root uid 10001 from a slim base image with no build tools.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's
[private vulnerability reporting](https://github.com/saiswaroopkakuru/runwise/security/advisories/new)
for this repository. You should get a response within a few days. Please include steps to
reproduce and the version or commit you tested.
