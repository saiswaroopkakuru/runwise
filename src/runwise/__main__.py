"""`python -m runwise` / `runwise`: run the service with uvicorn."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import uvicorn

from runwise.config import Settings


class JsonFormatter(logging.Formatter):
    _STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update({k: v for k, v in record.__dict__.items() if k not in self._STANDARD})
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Runwise incident triage service")
    parser.add_argument("--host", default=os.environ.get("RUNWISE_HOST", "0.0.0.0"))  # noqa: S104
    parser.add_argument("--port", type=int, default=int(os.environ.get("RUNWISE_PORT", "8080")))
    args = parser.parse_args()

    settings = Settings.from_env()
    configure_logging(settings.log_level)

    from runwise.app import create_app

    uvicorn.run(
        create_app(settings), host=args.host, port=args.port, log_config=None, access_log=False
    )


if __name__ == "__main__":
    main()
