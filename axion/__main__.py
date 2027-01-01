"""Command-line entry point for local experiments."""

import argparse
import logging
from pathlib import Path

from .grid import GRID_PROFILES
from .logging import configure_console_logging
from .sensors import SENSOR_FAULTS
from .simulation import CONTROLLERS, DURATION_SECONDS, SCENARIOS, Experiment, compare_experiments, run_experiment


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a headless Axion junction simulation.")
    parser.add_argument("--controller", choices=(*CONTROLLERS, "all"), default="fixed")
    parser.add_argument("--scenario", choices=SCENARIOS, default="four_way")
    parser.add_argument("--profile", choices=GRID_PROFILES, default="balanced", help="Grid demand profile")
    parser.add_argument("--independent", action="store_true", help="Disable coordination for grid adaptive control")
    parser.add_argument("--no-priority", action="store_true", help="Run the emergency profile without ambulance priority")
    parser.add_argument("--fault", choices=SENSOR_FAULTS, default="missing", help="Sensor failure for the outage profile")
    parser.add_argument("--no-fallback", action="store_true", help="Reuse the last trusted reading during the outage")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seconds", type=int, default=DURATION_SECONDS)
    parser.add_argument("--demand-scale", type=float, default=1)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    try:
        config = Experiment(
            "fixed" if args.controller == "all" else args.controller, args.seed, args.seconds,
            args.demand_scale, args.scenario, args.profile, args.independent, args.no_priority, args.fault,
            args.no_fallback,
        )
    except ValueError as error:
        parser.error(str(error))

    configure_console_logging()
    logger = logging.getLogger("axion")
    try:
        if args.controller == "all":
            compare_experiments(
                config.seed, config.duration_seconds, args.output, demand_scale=config.demand_scale,
                scenario=config.scenario,
                profile=config.profile, independent=config.independent, no_priority=config.no_priority,
                fault=config.fault, no_fallback=config.no_fallback,
            )
        else:
            run_experiment(config, args.output)
    except Exception:
        logger.exception("SUMO experiment failed", extra={"event": "experiment_failed"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
