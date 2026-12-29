"""Structured console logging shared by the local Axion commands."""

import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        event = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": "axion",
            "loggerName": record.name,
            "event": getattr(record, "event", "log"),
            "message": record.getMessage(),
        }
        for field in ("requestId", "traceId", "spanId", "method", "url", "responseStatus", "responseTime", "operation"):
            if hasattr(record, field):
                event[field] = getattr(record, field)
        if record.exc_info:
            event["failureType"] = type(record.exc_info[1]).__name__
            event["failureReason"] = str(record.exc_info[1])
            event["location"] = record.module
            event["exception"] = self.formatException(record.exc_info)
        return json.dumps(event)


def configure_console_logging(log_filter: logging.Filter | None = None) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    if log_filter is not None:
        handler.addFilter(log_filter)
    logging.basicConfig(level=logging.INFO, handlers=[handler])
