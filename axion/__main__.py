"""Command-line entry point for local experiments."""

import argparse
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from .simulation import CONTROLLERS, DURATION_SECONDS, Experiment, compare_experiments, run_experiment


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        event = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": "axion",
            "loggerName": record.name,
            "event": record.event,
            "message": record.getMessage(),
        }
        if record.exc_info:
            event["failureType"] = type(record.exc_info[1]).__name__
            event["failureReason"] = str(record.exc_info[1])
            event["location"] = record.module
            event["exception"] = self.formatException(record.exc_info)
        return json.dumps(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a headless Axion junction simulation.")
    parser.add_argument("--controller", choices=(*CONTROLLERS, "all"), default="fixed")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seconds", type=int, default=DURATION_SECONDS)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    try:
        config = Experiment(
            "fixed" if args.controller == "all" else args.controller, args.seed, args.seconds
        )
    except ValueError as error:
        parser.error(str(error))

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("axion")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        if args.controller == "all":
            compare_experiments(config.seed, config.duration_seconds, args.output)
        else:
            run_experiment(config, args.output)
    except Exception:
        logger.exception("SUMO experiment failed", extra={"event": "experiment_failed"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
