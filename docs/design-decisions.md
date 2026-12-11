# Design decisions

Short ADR-style notes on the choices that shape Runwise. Each one records the context,
what was decided and what it costs.

---

## ADR-001: Answer the webhook with 202 and triage in the background

**Context.** Alertmanager posts to webhook receivers synchronously and retries on failure
or timeout. Triage takes seconds (Kubernetes lookups plus an LLM call). Holding the request
open for that long ties up Alertmanager's notification pipeline, invites retries that cause
duplicate work, and couples alert delivery to the health of an LLM provider.

**Decision.** The webhook validates the payload, runs dedup and schedules one asyncio task
per alert, then returns `202 Accepted` with the accepted fingerprints. A semaphore bounds
concurrent triage (`RUNWISE_MAX_CONCURRENT_TRIAGE`, default 4) and a hard cap of 100 pending
tasks sheds load during an alert storm.

**Trade-offs.**
- Alertmanager no longer learns whether triage succeeded. That is visible in Runwise's own
  metrics instead (`runwise_triage_total{outcome}`), which is where it belongs.
- Tasks live in process memory. A crash loses in-flight work. Acceptable because
  Alertmanager re-sends firing alerts on `repeat_interval` and dedup state is lost too, so
  the alert gets triaged again.
- Under a real storm, dropping beyond 100 pending is a deliberate choice: an unbounded
  queue would turn an alert storm into an OOM of the triage service.

---

## ADR-002: A rule-based summarizer is both the no-key default and the LLM fallback

**Context.** A triage tool that needs an API key to do anything is hard to try, hard to test
in CI and useless during a provider outage, which is exactly when you might be getting paged.

**Decision.** `RuleBasedSummarizer` is deterministic and runs in-process. It recognises the
common Kubernetes failure signatures (OOMKilled, CrashLoopBackOff with exit code, image pull
errors, a rollout in the last 30 minutes), pulls Warning events and the last error-looking
log line as evidence, and turns the matched runbook's `## Checks` bullets into next steps.
It is the default provider, and the engine calls it whenever the LLM times out, refuses,
errors or returns something that fails validation.

**Trade-offs.**
- Its causes are generic compared to a model that can read a stack trace. Reports say which
  provider produced them and set `fallback_used`, so readers know what they are looking at.
- Two code paths must produce the same `TriageSummary` shape. That constraint is useful: it
  keeps the schema small and the report renderers provider-agnostic.
- It makes the whole service testable end to end without network access.

---

## ADR-003: Structured JSON-schema output instead of free text

**Context.** Free-text LLM output is hard to render consistently (Slack blocks, API, logs),
hard to test, and easy to pad. On-call needs the same five things every time.

**Decision.** The model is asked for a `TriageSummary` through the API's JSON-schema output
format: `headline`, `probable_cause`, `confidence` (`low`/`medium`/`high`), `evidence[]`,
`next_steps[]`, `escalate`. The response is parsed and validated with Pydantic
(`extra="forbid"`). Anything that fails is treated as an LLM failure and falls back to rules.

**Trade-offs.**
- Less room for nuance than prose. In practice the `evidence` list carries the nuance, and
  forcing a `confidence` value makes the model commit or say it does not know.
- Schema changes are breaking changes for consumers of the API and need versioning once
  there are external consumers.
- Constrained output is also a prompt-injection control: there is no free-form field that
  Runwise acts on.

---

## ADR-004: In-memory dedup and report store

**Context.** Runwise needs to remember which alerts it already triaged (to avoid paying for
an LLM call on every Alertmanager resend) and keep recent reports for the API.

**Decision.** `TTLDeduper` keeps fingerprints with an expiry (15 minutes by default) and
`ReportStore` keeps the last 200 reports in a bounded ordered dict. No database.

**Trade-offs.**
- One replica only. With two replicas behind a Service, both may triage the same alert and
  each serves a different history.
- State is lost on restart. Worst case is one duplicate triage and an empty history page.
- Zero operational dependencies, which matters for something you want running before your
  first incident, not after.

**When to change it.** Move dedup to Redis (a `SET key NX EX ttl` per fingerprint) when you
need more than one replica for availability. Move reports to Postgres when you want
history beyond a restart, search, or triage-quality scoring from on-call feedback. Both are
behind small classes with narrow interfaces, so the swap is local.

---

## ADR-005: Runbooks as markdown in git with front matter

**Context.** Runbooks already live as markdown in most teams' repos or wikis. A database
would need its own UI, backups and review process.

**Decision.** Runbooks are `*.md` files with YAML front matter (`id`, `title`, `alerts`,
`labels`, `keywords`). They are loaded at startup, scored against each alert and the top two
above a threshold are passed to the summarizer. The image bakes in `runbooks/`; in a cluster
you can mount your own directory from a ConfigMap or a git-sync sidecar.

**Trade-offs.**
- Changes go through pull requests and review, the same as code. That is the point.
- Loading at startup means a restart (or rollout) to pick up changes. Fine for a file that
  changes weekly, not hourly.
- Scoring is transparent and cheap (exact alert name, label filters, keywords) rather than
  embedding search. It is easy to reason about why a runbook matched, at the cost of missing
  runbooks whose authors chose different words. The score is in every report so mismatches
  are easy to spot.

---

## ADR-006: Official Anthropic SDK with server-side refusal fallback

**Context.** A hand-rolled HTTP client means re-implementing retries, timeouts, typed errors
and new API features. A wrapper library adds a dependency between Runwise and the API.

**Decision.** Use the official `anthropic` Python SDK (`AsyncAnthropic`) with one retry and
the configured timeout. Typed exceptions map directly onto metric outcomes (`timeout`,
`rate_limited`, `error`). Requests opt into the API's server-side fallback so that if a
safety classifier declines a request (log excerpts can contain alarming-looking text), the
API retries on a fallback model inside the same call instead of returning nothing. If the
response still ends in a refusal, the engine falls back to rules.

**Trade-offs.**
- Tied to one provider today. `LLMProvider` is a one-method protocol, so adding another is a
  new class, not a refactor.
- The SDK is an optional extra (`runwise[anthropic]`) so the core installs without it.

---

## ADR-007: Regex redaction, and its limits

**Context.** Container logs are the richest triage evidence and also the most likely place
for a credential to show up. Anything sent to an external API or posted to Slack must be
scrubbed first.

**Decision.** `Redactor` applies a fixed set of regexes to event messages and log lines
before they are stored or sent: secret-looking `key=value` pairs, Authorization headers,
AWS access key ids, JWTs, common API key prefixes (`sk-`, `ghp_`, `xox*-`), credentials in
connection strings, and email addresses. Teams add their own patterns with
`RUNWISE_EXTRA_REDACT_PATTERNS`.

**Trade-offs and limits.**
- Regexes catch known shapes, not arbitrary secrets. A random 32-character token printed
  without a telling key name will get through. High-entropy detection would catch more and
  also redact commit SHAs, pod hashes and trace ids that are useful evidence.
- Personal data beyond email (names, addresses, card numbers) is not covered by default.
- Alert labels and annotations are not redacted, on the assumption that they come from your
  own alerting rules.
- The honest control is the default: with `RUNWISE_LLM_PROVIDER=mock` nothing leaves the
  cluster. Turning on an external LLM is an explicit decision, and the data that would be
  sent is listed in `SECURITY.md`.
