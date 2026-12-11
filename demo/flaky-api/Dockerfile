# flaky-api: demo service for Runwise. Standard library only, so no pip install step.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app
COPY --chown=root:root app.py chaos.py ./

USER 10001:10001
EXPOSE 8080

CMD ["python", "/app/app.py"]
