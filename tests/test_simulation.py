import csv
from itertools import groupby
from pathlib import Path
from xml.etree import ElementTree

import pytest

from axion.simulation import CONTROLLERS, Experiment, compare_experiments, run_experiment, summarize_trips


@pytest.mark.parametrize(
    ("seed", "seconds"), [(-1, 60), (2**31, 60), (42, 0), (42, 1801)]
)
def test_rejects_invalid_experiment_values(seed: int, seconds: int) -> None:
    with pytest.raises(ValueError):
        Experiment("fixed", seed, seconds)


def test_trip_summary_accounts_for_unmet_demand(tmp_path: Path) -> None:
    tripinfo = tmp_path / "tripinfo.xml"
    tripinfo.write_text(
        '<tripinfos><tripinfo depart="0" arrival="11" duration="11" waitingTime="2" '
        'waitingCount="1"/><tripinfo depart="7" arrival="-1"/>'
        '<tripinfo depart="-1" arrival="-1"/></tripinfos>',
        encoding="utf-8",
    )
    assert summarize_trips(tripinfo) == {
        "completed_trips": 1,
        "unfinished_trips": 1,
        "unable_to_enter": 1,
        "completed_mean_wait_seconds": 2,
        "completed_mean_travel_seconds": 11,
        "completed_stops": 1,
    }


@pytest.mark.parametrize("controller", CONTROLLERS)
def test_sumo_junction_completes_trips(controller: str, tmp_path: Path) -> None:
    output = tmp_path / "run"
    result = run_experiment(Experiment(controller, seed=42, duration_seconds=120), output)
    assert result["completed_trips"] > 0
    assert result["collision_vehicle_events"] == 0
    assert result["controller"] == controller
    assert (output / "run.json").is_file()
    with (output / "traffic.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 120 * 4

    network = ElementTree.parse(output / "network.net.xml").getroot()
    indices = {
        edge.attrib["from"]: int(edge.attrib["linkIndex"])
        for edge in network.findall("connection[@tl='junction']")
    }
    directions = ("north_in", "south_in", "east_in", "west_in")
    states = [
        "".join(row["signal_state"][indices[direction]].upper() for direction in directions)
        for row in rows[::4]
    ]
    assert set(states) == {"GGRR", "YYRR", "RRRR", "RRGG", "RRYY"}
    with (output / "decisions.csv").open(newline="", encoding="utf-8") as file:
        decisions = list(csv.DictReader(file))
    assert all(row["controller"] == controller and row["reason"] for row in decisions)
    if controller in ("queue", "adaptive"):
        cycle = ("GGRR", "YYRR", "RRRR", "RRGG", "RRYY", "RRRR")
        phase_runs = [(state, sum(1 for _ in ticks)) for state, ticks in groupby(states)]
        for index, ((state, duration), decision) in enumerate(zip(phase_runs, decisions, strict=True)):
            assert state == cycle[index % len(cycle)]
            planned = int(decision["expected_duration_seconds"])
            if index < len(phase_runs) - 1:
                assert duration == planned
            if "G" in state:
                assert 15 <= planned <= 55
            elif "Y" in state:
                assert planned == 4
            else:
                assert planned == 2

    with pytest.raises(FileExistsError):
        run_experiment(Experiment(controller, seed=42, duration_seconds=120), output)


@pytest.mark.parametrize("controller", ["fixed", "adaptive"])
def test_fixed_seed_repeats_the_experiment(controller: str, tmp_path: Path) -> None:
    experiment = Experiment(controller, seed=42, duration_seconds=120)
    first, second = tmp_path / "first", tmp_path / "second"
    assert run_experiment(experiment, first) == run_experiment(experiment, second)
    assert (first / "traffic.csv").read_bytes() == (second / "traffic.csv").read_bytes()
    assert (first / "decisions.csv").read_bytes() == (second / "decisions.csv").read_bytes()


def test_grid_compares_mixed_demand_across_four_junctions(tmp_path: Path) -> None:
    output = tmp_path / "grid"
    compare_experiments(42, 180, output, scenario="grid")
    with (output / "comparison.csv").open(newline="", encoding="utf-8") as file:
        results = list(csv.DictReader(file))
    assert [row["controller"] for row in results] == list(CONTROLLERS)
    junctions = {"nw", "ne", "sw", "se"}
    for result in results:
        assert int(result["completed_trips"]) > 0
        assert result["collision_vehicle_events"] == "0"
        run = output / result["controller"]
        with (run / "traffic.csv").open(newline="", encoding="utf-8") as file:
            observations = list(csv.DictReader(file))
        assert len(observations) == 180 * 16
        assert {row["junction"] for row in observations} == junctions
        with (run / "decisions.csv").open(newline="", encoding="utf-8") as file:
            decisions = list(csv.DictReader(file))
        assert {row["junction"] for row in decisions} == junctions
        if result["controller"] in {"queue", "adaptive"}:
            initial_phases = ["north_south_green", "north_south_yellow", "all_red",
                              "east_west_green", "east_west_yellow", "all_red"]
            for junction in junctions:
                phases = [row["phase"] for row in decisions if row["junction"] == junction]
                start = phases.index("north_south_green")
                assert phases[start:start + 6] == initial_phases


def test_grid_coordination_reacts_to_an_obstruction_with_matched_departures(tmp_path: Path) -> None:
    coordinated = tmp_path / "coordinated"
    independent = tmp_path / "independent"
    for output, disabled in ((coordinated, False), (independent, True)):
        result = run_experiment(Experiment(
            "adaptive", 42, 250, 1.5, "grid", "obstruction", independent=disabled,
        ), output)
        assert result["coordinated"] is not disabled
        assert result["collision_vehicle_events"] == 0
        incident = ElementTree.parse(output / "tripinfo.xml").find("tripinfo[@id='obstruction']")
        assert float(incident.attrib["stopTime"]) == 150

    assert (coordinated / "demand.rou.xml").read_bytes() == (independent / "demand.rou.xml").read_bytes()
    with (coordinated / "decisions.csv").open(newline="", encoding="utf-8") as file:
        decisions = list(csv.DictReader(file))
    for junction, offset in {"nw": 0, "ne": 9, "sw": 9, "se": 18}.items():
        greens = [int(row["time_seconds"]) for row in decisions
                  if row["junction"] == junction and row["phase"] == "north_south_green"]
        assert greens[:2] == [offset, offset + 82]
    assert any(row["junction"] == "nw" and "Downstream occupancy" in row["reason"] for row in decisions)
    assert "Downstream occupancy" not in (independent / "decisions.csv").read_text(encoding="utf-8")
