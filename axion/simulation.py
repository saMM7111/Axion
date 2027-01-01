"""Run a headless junction experiment through TraCI."""

import csv
import json
import logging
import os
import socket
import subprocess
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import mean
from time import monotonic, sleep
from xml.etree import ElementTree

import sumo
import traci
from traci import constants
from traci.connection import Connection

from .control import CUSTOM_CONTROLLERS, NORTH_SOUTH, GreenSplit, Observation, Timing, choose_split, make_cycle
from .emergency import AMBULANCE_ID, BLOCKED_OCCUPANCY, PriorityRequest, priority_request
from .grid import GRID_OFFSETS, GRID_PROFILES, write_grid_demand
from .sensors import OUTAGE_BEGIN, OUTAGE_END, OUTAGE_JUNCTION, SENSOR_FAULTS, SensorEvent, SensorMonitor

SCENARIO_ROOT = Path(__file__).resolve().parents[1] / "scenarios"
SCENARIOS = ("four_way", "grid")
APPROACHES = ("north", "east", "south", "west")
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
    scenario: str = "four_way"
    profile: str = "balanced"
    independent: bool = False
    no_priority: bool = False
    fault: str = "missing"
    no_fallback: bool = False

    def __post_init__(self) -> None:
        if self.controller not in CONTROLLERS:
            raise ValueError(f"controller must be one of {', '.join(CONTROLLERS)}")
        if not 0 <= self.seed <= 2**31 - 1:
            raise ValueError("seed must be between 0 and 2147483647")
        if not 1 <= self.duration_seconds <= DURATION_SECONDS:
            raise ValueError(f"seconds must be between 1 and {DURATION_SECONDS}")
        if not 0.25 <= self.demand_scale <= 3:
            raise ValueError("demand scale must be between 0.25 and 3")
        if self.scenario not in SCENARIOS:
            raise ValueError(f"scenario must be one of {', '.join(SCENARIOS)}")
        if self.profile not in GRID_PROFILES:
            raise ValueError(f"profile must be one of {', '.join(GRID_PROFILES)}")
        if self.scenario != "grid" and (self.profile != "balanced" or self.independent):
            raise ValueError("Traffic profiles and independent control require the grid scenario")
        if self.no_priority and self.profile != "emergency":
            raise ValueError("Disabling emergency priority requires the emergency profile")
        if self.fault not in SENSOR_FAULTS:
            raise ValueError(f"fault must be one of {', '.join(SENSOR_FAULTS)}")
        if self.profile != "outage" and (self.fault != "missing" or self.no_fallback):
            raise ValueError("Sensor fault settings require the outage profile")

    @property
    def coordinated(self) -> bool:
        return self.scenario == "grid" and self.controller == "adaptive" and not self.independent

    @property
    def emergency_priority(self) -> bool:
        return self.profile == "emergency" and self.controller == "adaptive" and not self.no_priority


class ExperimentCancelled(Exception):
    """The caller stopped the simulation before it produced a result."""


@dataclass(frozen=True)
class JunctionSnapshot:
    junction: str
    signal_state: str
    reason: str
    observations: tuple[Observation, ...]
    signals: dict[str, str]
    sensor: SensorEvent | None


@dataclass(frozen=True)
class StepSnapshot(JunctionSnapshot):
    time_seconds: int
    junctions: tuple[JunctionSnapshot, ...]


def binary(name: str) -> str:
    suffix = ".exe" if os.name == "nt" else ""
    return str(Path(sumo.SUMO_HOME) / "bin" / f"{name}{suffix}")


def build_network(network: Path, config: Experiment) -> None:
    scenario = SCENARIO_ROOT / config.scenario
    result = subprocess.run(
        [
            binary("netconvert"),
            "--node-files", str(scenario / "junction.nod.xml"),
            "--edge-files", str(scenario / "junction.edg.xml"),
            "--connection-files", str(scenario / "junction.con.xml"),
            "--output-file", str(network),
            "--no-turnarounds", "true",
            "--tls.default-type", "actuated" if config.controller == "actuated" else "static",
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


def summarize_trips(tripinfo: Path, *, emergency: bool = False) -> dict[str, int | float | str | None]:
    completed = []
    unfinished = 0
    unable_to_enter = 0
    ambulance = None
    for trip in ElementTree.parse(tripinfo).getroot().iter("tripinfo"):
        if trip.attrib.get("id") == AMBULANCE_ID:
            ambulance = trip.attrib
            continue
        if trip.attrib.get("id") == "obstruction":
            continue
        if float(trip.attrib["depart"]) < 0:
            unable_to_enter += 1
        elif float(trip.attrib["arrival"]) < 0:
            unfinished += 1
        else:
            completed.append(trip.attrib)

    result = {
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
    if emergency:
        status = "not_scheduled"
        if ambulance is not None:
            if float(ambulance["depart"]) < 0:
                status = "unable_to_enter"
            elif float(ambulance["arrival"]) < 0:
                status = "unfinished"
            else:
                status = "completed"
        result.update(
            emergency_status=status,
            emergency_travel_seconds=float(ambulance["duration"]) if status == "completed" else None,
            emergency_wait_seconds=float(ambulance["waitingTime"]) if status == "completed" else None,
            emergency_depart_delay_seconds=(
                float(ambulance["departDelay"]) if status in ("completed", "unfinished") else None
            ),
        )
    return result


@dataclass
class JunctionRun:
    id: str
    lanes: dict[str, str]
    link_order: tuple[str, ...]
    downstream_lanes: dict[str, str]
    observations: list[Observation] = field(default_factory=list)
    served_ambulances: set[str] = field(default_factory=set)
    cycle: tuple[tuple[str, str, int], ...] = ()
    split: GreenSplit | None = None
    normal_north_south: int | None = None
    phase_index: int = 0
    next_switch: int = 0
    previous_state: str | None = None
    reason: str = ""
    sensor: SensorMonitor | None = None
    first_fallback_at: int | None = None

    def start_offset(self, offset: int) -> tuple[str, str, int]:
        half_green = TIMING.green_budget // 2
        self.split = GreenSplit(half_green, half_green, "Balanced green-wave startup")
        self.normal_north_south = half_green
        self.cycle = make_cycle(self.link_order, self.split, TIMING)
        remaining = offset
        for index in reversed(range(len(self.cycle))):
            phase, state, duration = self.cycle[index]
            if remaining <= duration:
                self.phase_index = (index + 1) % len(self.cycle)
                self.next_switch = remaining
                self.reason = f"Green-wave offset {offset} s. Cycle in progress at startup"
                return phase, state, remaining
            remaining -= duration
        raise ValueError("Green-wave offset must fit within a signal cycle")

    def next_phase(
        self, controller: str, downstream: tuple[float, float] = (0.0, 0.0),
        priority: PriorityRequest | None = None, *, fallback_enabled: bool = True,
    ) -> tuple[str, str, int]:
        if self.phase_index == 0:
            if self.sensor is not None and self.sensor.mode != "normal":
                if fallback_enabled and self.sensor.mode in {"fallback", "recovering"}:
                    half = TIMING.green_budget // 2
                    self.split = GreenSplit(half, half, "Sensor fallback. Balanced green until readings recover")
                    if self.first_fallback_at is None:
                        self.first_fallback_at = self.next_switch
                else:
                    split = choose_split(controller, list(self.sensor.last_good), TIMING, self.normal_north_south)
                    self.split = GreenSplit(split.north_south, split.east_west, "Using the last trusted sensor sample")
            else:
                self.split = choose_split(controller, self.observations, TIMING, self.normal_north_south, downstream)
            self.normal_north_south = self.split.north_south
            if priority is not None:
                minimum = TIMING.minimum_split
                maximum = TIMING.green_budget - minimum
                north_south = maximum if priority.approach in NORTH_SOUTH else minimum
                self.split = GreenSplit(
                    north_south, TIMING.green_budget - north_south,
                    f"Emergency priority for {priority.vehicle_id} from {priority.approach}. "
                    f"Estimated arrival in {priority.eta_seconds:.0f} s. Priority expires after this cycle",
                )
                self.served_ambulances.add(priority.vehicle_id)
            self.cycle = make_cycle(self.link_order, self.split, TIMING)
            self.observations.clear()
        phase, state, duration = self.cycle[self.phase_index]
        self.reason = self.split.reason if phase.endswith("green") else "Scheduled clearance"
        self.next_switch += duration
        self.phase_index = (self.phase_index + 1) % len(self.cycle)
        return phase, state, duration


def read_junctions(network: Path) -> list[JunctionRun]:
    root = ElementTree.parse(network).getroot()
    positions = {
        node.attrib["id"]: (float(node.attrib["x"]), float(node.attrib["y"]))
        for node in root.findall("junction")
    }
    origins = {edge.attrib["id"]: edge.attrib["from"] for edge in root.findall("edge[@from]")}
    lanes: dict[str, dict[str, str]] = {item.attrib["id"]: {} for item in root.findall("tlLogic")}
    indices: dict[str, dict[int, str]] = {junction: {} for junction in lanes}
    downstream: dict[str, dict[str, str]] = {junction: {} for junction in lanes}
    for link in root.findall("connection[@tl]"):
        edge, junction = link.attrib["from"], link.attrib["tl"]
        x, y = positions[junction]
        origin_x, origin_y = positions[origins[edge]]
        dx, dy = origin_x - x, origin_y - y
        if link.attrib["dir"] != "s" or (dx == 0) == (dy == 0):
            raise ValueError(f"Junction {junction} requires straight links on cardinal approaches")
        approach = ("north" if dy > 0 else "south") if dx == 0 else ("east" if dx > 0 else "west")
        index = int(link.attrib["linkIndex"])
        if approach in lanes[junction] or index in indices[junction]:
            raise ValueError(f"Junction {junction} requires one link per approach")
        lanes[junction][approach] = f"{edge}_{link.attrib['fromLane']}"
        downstream[junction][approach] = f"{link.attrib['to']}_{link.attrib['toLane']}"
        indices[junction][index] = approach
    observed_lanes = {lane for inbound in lanes.values() for lane in inbound.values()}
    junctions = []
    for junction, inbound in lanes.items():
        if set(inbound) != set(APPROACHES) or set(indices[junction]) != set(range(len(APPROACHES))):
            raise ValueError(f"Junction {junction} requires four separately controlled approaches")
        junctions.append(JunctionRun(
            junction, {approach: inbound[approach] for approach in APPROACHES},
            tuple(indices[junction][index] for index in range(len(APPROACHES))),
            {approach: lane for approach, lane in downstream[junction].items() if lane in observed_lanes},
        ))
    if not junctions:
        raise ValueError("Scenario must contain at least one signalized junction")
    return junctions


def downstream_occupancy(junction: JunctionRun, samples: dict) -> tuple[float, float]:
    north_south = east_west = 0.0
    for approach, lane in junction.downstream_lanes.items():
        occupancy = samples.get(lane, {}).get(constants.LAST_STEP_OCCUPANCY, 0.0)
        if approach in NORTH_SOUTH:
            north_south = max(north_south, occupancy)
        else:
            east_west = max(east_west, occupancy)
    return north_south, east_west


def run_steps(
    connection: Connection, config: Experiment, output: Path, junctions: list[JunctionRun],
    on_step: Callable[[StepSnapshot], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    traffic_light = connection.trafficlight
    custom = config.controller in CUSTOM_CONTROLLERS
    outage = next((junction for junction in junctions if junction.id == OUTAGE_JUNCTION), None)
    if config.profile == "outage" and custom and outage is not None:
        outage.sensor = SensorMonitor(config.fault)
    monitoring = outage is not None and outage.sensor is not None
    lanes = [lane for junction in junctions for lane in junction.lanes.values()]
    previous_ids: dict[str, set[str]] = {lane: set() for lane in lanes}
    arrivals = {lane: deque(maxlen=15) for lane in lanes}
    variables = [constants.LAST_STEP_VEHICLE_ID_LIST, constants.LAST_STEP_VEHICLE_HALTING_NUMBER,
                 constants.VAR_WAITING_TIME]
    if config.coordinated or config.emergency_priority:
        variables.append(constants.LAST_STEP_OCCUPANCY)
    for lane in lanes:
        connection.lane.subscribe(lane, variables)
    for junction in junctions:
        junction.reason = f"SUMO {config.controller} program"
    collisions = 0
    samples = {}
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
        if config.coordinated:
            for junction in junctions:
                offset = GRID_OFFSETS[junction.id]
                if offset:
                    phase, state, duration = junction.start_offset(offset)
                    traffic_light.setRedYellowGreenState(junction.id, state)
                    decisions.writerow([
                        0, junction.id, config.controller, phase, state, duration, junction.reason,
                    ])
        for second in range(config.duration_seconds):
            if cancelled is not None and cancelled():
                raise ExperimentCancelled
            if custom:
                controller_samples = samples
                if monitoring and outage.sensor.mode != "normal":
                    controller_samples = {lane: data for lane, data in samples.items() if lane not in outage.lanes.values()}
                for junction in junctions:
                    if second != junction.next_switch:
                        continue
                    downstream = downstream_occupancy(junction, controller_samples) if config.coordinated else (0.0, 0.0)
                    request = None
                    if config.emergency_priority and junction.phase_index == 0:
                        blocked = {approach for approach, lane in junction.downstream_lanes.items()
                                   if samples.get(lane, {}).get(constants.LAST_STEP_OCCUPANCY, 0.0) >= BLOCKED_OCCUPANCY}
                        request = priority_request(connection.vehicle, junction.id, junction.link_order,
                                                   junction.served_ambulances, blocked)
                    phase, state, duration = junction.next_phase(
                        config.controller, downstream, request, fallback_enabled=not config.no_fallback,
                    )
                    traffic_light.setRedYellowGreenState(junction.id, state)
                    decisions.writerow([
                        second, junction.id, config.controller, phase, state, duration, junction.reason,
                    ])

            connection.simulationStep()
            collisions += connection.simulation.getCollidingVehiclesNumber()
            samples = connection.lane.getAllSubscriptionResults()
            snapshots = []
            for junction in junctions:
                signal = traffic_light.getRedYellowGreenState(junction.id)
                if not custom and signal != junction.previous_state:
                    decisions.writerow([
                        second, junction.id, config.controller, traffic_light.getPhase(junction.id), signal,
                        traffic_light.getNextSwitch(junction.id) - second, junction.reason,
                    ])
                    junction.previous_state = signal

                step_observations = []
                for approach, lane in junction.lanes.items():
                    sample = samples[lane]
                    vehicle_ids = set(sample[constants.LAST_STEP_VEHICLE_ID_LIST])
                    arrivals[lane].append(len(vehicle_ids - previous_ids[lane]))
                    previous_ids[lane] = vehicle_ids
                    obs = Observation(
                        second + 1, junction.id, approach, len(vehicle_ids),
                        sample[constants.LAST_STEP_VEHICLE_HALTING_NUMBER], sample[constants.VAR_WAITING_TIME],
                        sum(arrivals[lane]),
                    )
                    if custom and junction.sensor is None:
                        junction.observations.append(obs)
                    if on_step is not None or junction.sensor is not None:
                        step_observations.append(obs)
                    traffic.writerow([
                        obs.time_seconds, obs.junction, obs.approach, obs.vehicles, obs.queued,
                        obs.wait_seconds, signal, obs.arrivals, obs.source, obs.age_seconds, obs.quality,
                    ])
                sensor_state = None
                if junction.sensor is not None:
                    reading = tuple(step_observations)
                    old_mode = junction.sensor.mode
                    accepted = junction.sensor.read(second + 1, reading)
                    if old_mode != junction.sensor.mode:
                        junction.observations.clear()
                        logger.info("Simulated sensor changed to %s at %s s", junction.sensor.mode, second + 1,
                                    extra={"event": "sensor_mode_changed", "component": junction.id})
                        if accepted:
                            junction.normal_north_south = None
                    if accepted:
                        junction.observations.extend(reading)
                    sensor_state = (junction.sensor.events[-1] if junction.sensor.events
                                    else SensorEvent(0, junction.id, "normal", "Fresh sensor readings"))
                if on_step is not None:
                    signals = dict(zip(junction.link_order, signal, strict=True))
                    snapshots.append(JunctionSnapshot(
                        junction.id, signal, junction.reason, tuple(step_observations), signals, sensor_state,
                    ))
            if on_step is not None:
                first = snapshots[0]
                on_step(StepSnapshot(
                    first.junction, first.signal_state, first.reason, first.observations, first.signals, first.sensor,
                    second + 1, tuple(snapshots) if len(snapshots) > 1 else (),
                ))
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
    build_network(network, config)
    junctions = read_junctions(network)
    if cancelled is not None and cancelled():
        raise ExperimentCancelled

    routes = SCENARIO_ROOT / config.scenario / "demand.rou.xml"
    if config.scenario == "grid":
        schedule = output / routes.name
        write_grid_demand(routes, schedule, network, config.seed, config.duration_seconds, config.demand_scale,
                          config.profile)
        routes = schedule
    elif config.demand_scale != 1:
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
        collisions = run_steps(connection, config, output, junctions, on_step, cancelled)

    if cancelled is not None and cancelled():
        raise ExperimentCancelled
    result = {
        "scenario": config.scenario,
        "controller": config.controller,
        "seed": config.seed,
        "duration_seconds": config.duration_seconds,
        "demand_scale": config.demand_scale,
        "sumo_version": simulator_version,
        "traci_protocol_version": api_version,
        "collision_vehicle_events": collisions,
        **summarize_trips(tripinfo, emergency=config.profile == "emergency"),
    }
    if config.scenario == "grid":
        result.update(profile=config.profile, coordinated=config.coordinated)
    if config.profile == "emergency":
        result["emergency_priority"] = config.emergency_priority
    if config.profile == "outage":
        affected = next(junction for junction in junctions if junction.id == OUTAGE_JUNCTION)
        incidents = affected.sensor.events if affected.sensor is not None else []
        recovered = next((event for event in incidents if event.mode == "normal"), None)
        result.update(
            sensor_fault=config.fault,
            sensor_fallback_enabled=affected.sensor is not None and not config.no_fallback,
            sensor_detection_seconds=incidents[0].time_seconds - OUTAGE_BEGIN if incidents else None,
            sensor_recovery_seconds=recovered.time_seconds - OUTAGE_END if recovered is not None else None,
            sensor_fallback_applied_seconds=(affected.first_fallback_at - OUTAGE_BEGIN
                                             if affected.first_fallback_at is not None else None),
            sensor_events=[asdict(event) for event in incidents],
        )
    manifest = output / "run.json.tmp"
    manifest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    manifest.replace(output / "run.json")
    logger.info(
        "Completed SUMO %s experiment with seed %s", config.controller, config.seed,
        extra={"event": "experiment_completed"},
    )
    return result


def compare_experiments(
    seed: int, duration_seconds: int, output: Path, *, demand_scale: float = 1.0, scenario: str = "four_way",
    profile: str = "balanced", independent: bool = False, no_priority: bool = False,
    fault: str = "missing", no_fallback: bool = False,
) -> None:
    configs = [Experiment(controller, seed, duration_seconds, demand_scale, scenario, profile, independent,
                          no_priority, fault, no_fallback) for controller in CONTROLLERS]
    output.mkdir(parents=True, exist_ok=False)
    runs = [run_experiment(config, output / config.controller) for config in configs]
    # Include vehicle types and unfinished or undeparted demand in the comparison.
    demand = [
        {
            (trip.attrib["id"], trip.attrib["vType"])
            for trip in ElementTree.parse(output / config.controller / "tripinfo.xml").iter("tripinfo")
        }
        for config in configs
    ]
    if any(vehicles != demand[0] for vehicles in demand[1:]):
        raise RuntimeError("Controller runs produced different vehicle demand")
    if scenario == "grid":
        schedules = [(output / config.controller / "demand.rou.xml").read_bytes() for config in configs]
        if any(schedule != schedules[0] for schedule in schedules[1:]):
            raise RuntimeError("Controller runs used different departure schedules")
    report = output / "comparison.csv.tmp"
    with report.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=[key for key in runs[0] if key != "sensor_events"], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(runs)
    report.replace(output / "comparison.csv")
