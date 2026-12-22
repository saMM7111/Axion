import csv
from pathlib import Path
from xml.etree import ElementTree

import pytest

from axion.simulation import Experiment, run_experiment, summarize_trips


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


@pytest.mark.parametrize("controller", ["fixed", "actuated"])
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
    states = {
        "".join(row["signal_state"][indices[direction]].upper() for direction in directions)
        for row in rows
    }
    assert states == {"GGRR", "YYRR", "RRRR", "RRGG", "RRYY"}

    with pytest.raises(FileExistsError):
        run_experiment(Experiment(controller, seed=42, duration_seconds=120), output)


def test_fixed_seed_repeats_the_experiment(tmp_path: Path) -> None:
    experiment = Experiment("fixed", seed=42, duration_seconds=120)
    first, second = tmp_path / "first", tmp_path / "second"
    assert run_experiment(experiment, first) == run_experiment(experiment, second)
    assert (first / "traffic.csv").read_bytes() == (second / "traffic.csv").read_bytes()
