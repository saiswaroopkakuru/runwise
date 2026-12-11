# syntax=docker/dockerfile:1.7

# ---- builder: install the package and its extras into an isolated venv ----
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# Installing the local package; its dependency ranges live in pyproject.toml.
# hadolint ignore=DL3013
RUN pip install ".[kubernetes,anthropic]"

# ---- runtime: slim image, no build tools, non-root ----
FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="runwise" \
      org.opencontainers.image.description="AI-assisted incident triage for Kubernetes alerts" \
      org.opencontainers.image.source="https://github.com/saiswaroopkakuru/runwise" \
      org.opencontainers.image.licenses="MIT"

RUN groupadd --system --gid 10001 runwise \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin runwise

COPY --from=builder /opt/venv /opt/venv
COPY runbooks /app/runbooks

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    RUNWISE_RUNBOOK_DIR=/app/runbooks

WORKDIR /app
USER 10001:10001
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2).status == 200 else 1)"]

ENTRYPOINT ["runwise"]
