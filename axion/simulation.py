"""Run a headless, four-way junction experiment through TraCI."""

import csv
import json
import logging
import os
import socket
import subprocess
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from time import monotonic, sleep
from xml.etree import ElementTree

import sumo
import traci
from traci.connection import Connection

from .control import CUSTOM_CONTROLLERS, Observation, Timing, choose_split, make_cycle

SCENARIO = Path(__file__).resolve().parents[1] / "scenarios" / "four_way"
APPROACHES = ("north", "east", "south", "west")
LANES = {f"{approach}_in_0": approach for approach in APPROACHES}
THROUGH_LINKS = {
    "north_in_0": "south_out_0",
    "east_in_0": "west_out_0",
    "south_in_0": "north_out_0",
    "west_in_0": "east_out_0",
}
JUNCTION = "junction"
DURATION_SECONDS = 1800
CONTROLLERS = ("fixed", "actuated", *CUSTOM_CONTROLLERS)
TIMING = Timing()
SUMO_START_TIMEOUT = 6
SUMO_IO_TIMEOUT = 2
SUMO_EXIT_TIMEOUT = 2
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Experiment:
    controller: str
    seed: int
    duration_seconds: int = DURATION_SECONDS
    demand_scale: float = 1.0

    def __post_init__(self) -> None:
        if self.controller not in CONTROLLERS:
            raise ValueError(f"controller must be one of {', '.join(CONTROLLERS)}")
        if not 0 <= self.seed <= 2**31 - 1:
            raise ValueError("seed must be between 0 and 2147483647")
        if not 1 <= self.duration_seconds <= DURATION_SECONDS:
            raise ValueError(f"seconds must be between 1 and {DURATION_SECONDS}")
        if not 0.25 <= self.demand_scale <= 3:
            raise ValueError("demand scale must be between 0.25 and 3")


class ExperimentCancelled(Exception):
    """The caller stopped the simulation before it produced a result."""


@dataclass(frozen=True)
class StepSnapshot:
    time_seconds: int
    junction: str
    signal_state: str
    reason: str
    observations: tuple[Observation, ...]
    signals: dict[str, str]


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
            "--tls.default-type", "actuated" if controller == "actuated" else "static",
            "--tls.green.time", str(TIMING.green_budget // 2),
            "--tls.yellow.time", str(TIMING.yellow),
            "--tls.allred.time", str(TIMING.all_red),
        ],
        capture_output=True,
        text=True,
        timeout=8,
    )
    if result.returncode:
        raise RuntimeError(f"netconvert failed with exit code {result.returncode}: {result.stderr}")


@contextmanager
def sumo_connection(
    command: list[str], log: Path, cancelled: Callable[[], bool] | None = None
):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    with log.open("w", encoding="utf-8") as stream:
        process = subprocess.Popen(
            [*command, "--remote-port", str(port)], stdout=stream, stderr=subprocess.STDOUT,
        )
        connection = None
        deadline = monotonic() + SUMO_START_TIMEOUT
        try:
            while connection is None:
                if cancelled is not None and cancelled():
                    raise ExperimentCancelled
                if process.poll() is not None:
                    raise RuntimeError("SUMO exited during startup. See sumo.log for details.")
                try:
                    connection = traci.connect(host="127.0.0.1", port=port, numRetries=0, proc=process)
                except (traci.FatalTraCIError, traci.TraCIException) as error:
                    if monotonic() >= deadline:
                        raise TimeoutError("SUMO did not accept a TraCI connection") from error
                    sleep(0.05)
            # TraCI 1.29 exposes its socket without a public read-timeout setter.
            connection._socket.settimeout(SUMO_IO_TIMEOUT)
            yield connection
        finally:
            try:
                if connection is not None:
                    connection.close(wait=False)
            except (traci.FatalTraCIError, traci.TraCIException, OSError):
                logger.warning("SUMO did not acknowledge its close request", extra={"event": "sumo_close_failed"})
            finally:
                try:
                    process.wait(timeout=SUMO_EXIT_TIMEOUT)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=SUMO_EXIT_TIMEOUT)
        if process.returncode:
            raise RuntimeError("SUMO did not exit cleanly. See sumo.log for details.")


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


def run_steps(
    connection: Connection, config: Experiment, output: Path,
    on_step: Callable[[StepSnapshot], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    traffic_light = connection.trafficlight
    custom = config.controller in CUSTOM_CONTROLLERS
    ordered_approaches = ()
    if custom or on_step is not None:
        links = traffic_light.getControlledLinks(JUNCTION)
        if any(len(group) != 1 or THROUGH_LINKS.get(group[0][0]) != group[0][1] for group in links):
            raise ValueError("The four-way controller requires one straight movement per signal")
        ordered_approaches = tuple(LANES[group[0][0]] for group in links)
        if sorted(ordered_approaches) != sorted(APPROACHES):
            raise ValueError("The four-way controller requires each approach exactly once")

    observations: list[Observation] = []
    previous_ids: dict[str, set[str]] = {lane: set() for lane in LANES}
    arrivals = {lane: deque(maxlen=15) for lane in LANES}
    cycle = ()
    phase_index = 0
    next_switch = 0
    previous_north_south = None
    previous_state = None
    reason = f"SUMO {config.controller} program"
    collisions = 0
    with (
        (output / "traffic.csv").open("w", encoding="utf-8", newline="") as traffic_file,
        (output / "decisions.csv").open("w", encoding="utf-8", newline="") as decisions_file,
    ):
        traffic = csv.writer(traffic_file)
        decisions = csv.writer(decisions_file)
        traffic.writerow([
            "time_seconds", "junction", "approach", "vehicles", "queued",
            "lane_wait_seconds", "signal_state", "arrivals_last_15_seconds", "source",
            "age_seconds", "quality",
        ])
        decisions.writerow([
            "time_seconds", "junction", "controller", "phase", "signal_state",
            "expected_duration_seconds", "reason",
        ])
        for second in range(config.duration_seconds):
            if cancelled is not None and cancelled():
                raise ExperimentCancelled
            if custom and second == next_switch:
                if phase_index == 0:
                    split = choose_split(config.controller, observations, TIMING, previous_north_south)
                    observations.clear()
                    previous_north_south = split.north_south
                    cycle = make_cycle(ordered_approaches, split, TIMING)
                phase, state, duration = cycle[phase_index]
                reason = split.reason if phase.endswith("green") else "Scheduled clearance"
                traffic_light.setRedYellowGreenState(JUNCTION, state)
                decisions.writerow([second, JUNCTION, config.controller, phase, state, duration, reason])
                next_switch += duration
                phase_index = (phase_index + 1) % len(cycle)

            connection.simulationStep()
            collisions += connection.simulation.getCollidingVehiclesNumber()
            signal = traffic_light.getRedYellowGreenState(JUNCTION)
            if not custom and signal != previous_state:
                decisions.writerow([
                    second, JUNCTION, config.controller, traffic_light.getPhase(JUNCTION), signal,
                    traffic_light.getNextSwitch(JUNCTION) - second, reason,
                ])
                previous_state = signal

            step_observations = []
            for lane, approach in LANES.items():
                vehicle_ids = set(connection.lane.getLastStepVehicleIDs(lane))
                arrivals[lane].append(len(vehicle_ids - previous_ids[lane]))
                previous_ids[lane] = vehicle_ids
                obs = Observation(
                    second + 1, JUNCTION, approach, len(vehicle_ids),
                    connection.lane.getLastStepHaltingNumber(lane),
                    connection.lane.getWaitingTime(lane),
                    sum(arrivals[lane]),
                )
                if custom:
                    observations.append(obs)
                if on_step is not None:
                    step_observations.append(obs)
                traffic.writerow([
                    obs.time_seconds, obs.junction, obs.approach, obs.vehicles, obs.queued,
                    obs.wait_seconds, signal, obs.arrivals, obs.source, obs.age_seconds, obs.quality,
                ])
            if on_step is not None:
                signals = dict(zip(ordered_approaches, signal, strict=True))
                on_step(StepSnapshot(second + 1, JUNCTION, signal, reason, tuple(step_observations), signals))
    return collisions


def run_experiment(
    config: Experiment, output: Path, *,
    on_step: Callable[[StepSnapshot], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict:
    if cancelled is not None and cancelled():
        raise ExperimentCancelled
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    network = output / "network.net.xml"
    tripinfo = output / "tripinfo.xml"
    build_network(network, config.controller)
    if cancelled is not None and cancelled():
        raise ExperimentCancelled

    routes = SCENARIO / "demand.rou.xml"
    if config.demand_scale != 1:
        demand = ElementTree.parse(routes)
        for flow in demand.getroot().findall("flow"):
            probability = float(flow.attrib["probability"]) * config.demand_scale
            flow.set("probability", str(min(1, probability)))
        routes = output / routes.name
        demand.write(routes, encoding="utf-8", xml_declaration=True)

    logger.info(
        "Started SUMO %s experiment with seed %s", config.controller, config.seed,
        extra={"event": "experiment_started"},
    )
    command = [
        binary("sumo"),
        "--net-file", str(network),
        "--route-files", str(routes),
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
    ]
    with sumo_connection(command, output / "sumo.log", cancelled) as connection:
        api_version, simulator_version = connection.getVersion()
        collisions = run_steps(connection, config, output, on_step, cancelled)

    if cancelled is not None and cancelled():
        raise ExperimentCancelled
    result = {
        "scenario": "four_way",
        "controller": config.controller,
        "seed": config.seed,
        "duration_seconds": config.duration_seconds,
        "demand_scale": config.demand_scale,
        "sumo_version": simulator_version,
        "traci_protocol_version": api_version,
        "collision_vehicle_events": collisions,
        **summarize_trips(tripinfo),
    }
    manifest = output / "run.json.tmp"
    manifest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    manifest.replace(output / "run.json")
    logger.info(
        "Completed SUMO %s experiment with seed %s", config.controller, config.seed,
        extra={"event": "experiment_completed"},
    )
    return result


def compare_experiments(
    seed: int, duration_seconds: int, output: Path, *, demand_scale: float = 1.0
) -> None:
    configs = [Experiment(controller, seed, duration_seconds, demand_scale) for controller in CONTROLLERS]
    output.mkdir(parents=True, exist_ok=False)
    runs = [run_experiment(config, output / config.controller) for config in configs]
    # Compare demand by vehicle ID, including unfinished and undeparted vehicles.
    demand = [
        {
            trip.attrib["id"]
            for trip in ElementTree.parse(output / config.controller / "tripinfo.xml").iter("tripinfo")
        }
        for config in configs
    ]
    if any(ids != demand[0] for ids in demand[1:]):
        raise RuntimeError("Controller runs produced different vehicle demand")
    report = output / "comparison.csv.tmp"
    with report.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(runs[0]))
        writer.writeheader()
        writer.writerows(runs)
    report.replace(output / "comparison.csv")
