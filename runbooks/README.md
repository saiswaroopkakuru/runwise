# Runbooks

Each runbook is a markdown file with YAML front matter. Runwise scores every runbook
against an incoming alert and passes the best one or two to the summarizer.

| Field      | Required | Meaning                                                          |
|------------|----------|------------------------------------------------------------------|
| `id`       | yes      | Unique, stable id                                                |
| `title`    | yes      | Human title shown in reports                                     |
| `alerts`   | no       | Alert names this runbook is written for (exact match, +1.0)      |
| `labels`   | no       | Label filters; all must match the alert or the runbook is skipped |
| `keywords` | no       | Words matched against the alert name and annotations (up to +0.5) |

The `## Checks` section is special: when no LLM is configured, its bullet points become
the report's next steps. Write them as commands someone can paste.
