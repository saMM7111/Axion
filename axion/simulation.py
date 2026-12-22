"""Run a headless, four-way junction experiment through TraCI."""

import csv
import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree

import sumo
import traci

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "four_way"
APPROACHES = ("north", "east", "south", "west")
DURATION_SECONDS = 1800
CONTROLLERS = ("fixed", "actuated")
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Experiment:
    controller: str
    seed: int
    duration_seconds: int = DURATION_SECONDS

    def __post_init__(self) -> None:
        if self.controller not in CONTROLLERS:
            raise ValueError("controller must be fixed or actuated")
        if not 0 <= self.seed <= 2**31 - 1:
            raise ValueError("seed must be between 0 and 2147483647")
        if not 1 <= self.duration_seconds <= DURATION_SECONDS:
            raise ValueError(f"seconds must be between 1 and {DURATION_SECONDS}")


def binary(name: str) -> str:
    suffix = ".exe" if os.name == "nt" else ""
    return str(Path(sumo.SUMO_HOME) / "bin" / f"{name}{suffix}")


def build_network(network: Path, controller: str) -> None:
    result = subprocess.run(
        [
            binary("netconvert"),
            "--node-files", str(SCENARIO / "junction.nod.xml"),
            "--edge-files", str(SCENARIO / "junction.edg.xml"),
            "--connection-files", str(SCENARIO / "junction.con.xml"),
            "--output-file", str(network),
            "--no-turnarounds", "true",
            "--tls.default-type", "static" if controller == "fixed" else "actuated",
            "--tls.green.time", "35",
            "--tls.yellow.time", "4",
            "--tls.allred.time", "2",
            "--tls.cycle.time", "82",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError(f"netconvert failed with exit code {result.returncode}: {result.stderr}")


def summarize_trips(tripinfo: Path) -> dict[str, int | float | None]:
    completed = []
    unfinished = 0
    unable_to_enter = 0
    for trip in ElementTree.parse(tripinfo).getroot().iter("tripinfo"):
        if float(trip.attrib["depart"]) < 0:
            unable_to_enter += 1
        elif float(trip.attrib["arrival"]) < 0:
            unfinished += 1
        else:
            completed.append(trip.attrib)

    return {
        "completed_trips": len(completed),
        "unfinished_trips": unfinished,
        "unable_to_enter": unable_to_enter,
        "completed_mean_wait_seconds": (
            mean(float(trip["waitingTime"]) for trip in completed) if completed else None
        ),
        "completed_mean_travel_seconds": (
            mean(float(trip["duration"]) for trip in completed) if completed else None
        ),
        "completed_stops": sum(int(trip["waitingCount"]) for trip in completed),
    }


def run_experiment(config: Experiment, output: Path) -> dict:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    network = output / "network.net.xml"
    tripinfo = output / "tripinfo.xml"
    build_network(network, config.controller)

    logger.info("Started SUMO experiment", extra={"event": "experiment_started"})
    with (output / "sumo.log").open("w", encoding="utf-8") as simulator_log:
        api_version, simulator_version = traci.start(
            [
                binary("sumo"),
                "--net-file", str(network),
                "--route-files", str(SCENARIO / "demand.rou.xml"),
                "--begin", "0",
                "--end", str(config.duration_seconds),
                "--step-length", "1",
                "--seed", str(config.seed),
                "--no-step-log", "true",
                "--no-duration-log", "true",
                "--time-to-teleport", "-1",
                "--tripinfo-output", str(tripinfo),
                "--tripinfo-output.write-unfinished", "true",
                "--tripinfo-output.write-undeparted", "true",
            ],
            numRetries=5,
            stdout=simulator_log,
        )
        collisions = 0
        try:
            connection = traci.getConnection()
            with (output / "traffic.csv").open("w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow([
                    "time_seconds", "junction", "approach", "vehicles", "queued",
                    "lane_wait_seconds", "signal_state",
                ])
                for second in range(1, config.duration_seconds + 1):
                    connection.simulationStep()
                    collisions += connection.simulation.getCollidingVehiclesNumber()
                    signal = connection.trafficlight.getRedYellowGreenState("junction")
                    for approach in APPROACHES:
                        lane = f"{approach}_in_0"
                        writer.writerow([
                            second, "junction", approach,
                            connection.lane.getLastStepVehicleNumber(lane),
                            connection.lane.getLastStepHaltingNumber(lane),
                            connection.lane.getWaitingTime(lane),
                            signal,
                        ])
        finally:
            traci.close()

    result = {
        "scenario": "four_way",
        "controller": config.controller,
        "seed": config.seed,
        "duration_seconds": config.duration_seconds,
        "sumo_version": simulator_version,
        "traci_protocol_version": api_version,
        "collision_vehicle_events": collisions,
        **summarize_trips(tripinfo),
    }
    manifest = output / "run.json.tmp"
    manifest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    manifest.replace(output / "run.json")
    logger.info("Completed SUMO experiment", extra={"event": "experiment_completed"})
    return result
