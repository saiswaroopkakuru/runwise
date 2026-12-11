# Contributing

Thanks for taking a look. Issues and pull requests are welcome.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

## Before you open a pull request

```bash
ruff check .
ruff format .
mypy
pytest --cov=runwise --cov-fail-under=85
```

CI runs the same checks on Python 3.11, 3.12 and 3.13, plus `helm lint`, `terraform validate`
and a Docker build.

## Guidelines

- Keep the pipeline degrading, not failing: a new stage or provider must have a fallback
  path and a test for it.
- Anything that can send cluster data off the cluster goes through `runwise.redact.Redactor`.
- New runbooks go in `runbooks/` with front matter (see `runbooks/README.md`). Write the
  `## Checks` bullets as commands someone can paste at 3am.
- New metrics use the `runwise_` prefix and a bounded label set.
- One logical change per pull request, with a short description of the why.
