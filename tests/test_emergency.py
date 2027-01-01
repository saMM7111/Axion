import csv
from pathlib import Path

import pytest

from axion.emergency import ambulance_route, priority_request
from axion.simulation import Experiment, run_experiment


def test_route_uses_travel_time_and_avoids_closed_edges(tmp_path: Path) -> None:
    network = tmp_path / "network.xml"
    network.write_text("""<net>
        <edge id="entry" from="a"><lane length="20" speed="10"/></edge>
        <edge id="short" from="b"><lane length="30" speed="10"/></edge>
        <edge id="long" from="b"><lane length="40" speed="5"/></edge>
        <edge id="exit" from="c"><lane length="20" speed="10"/></edge>
        <connection from="entry" to="short"/><connection from="short" to="exit"/>
        <connection from="entry" to="long"/><connection from="long" to="exit"/>
    </net>""", encoding="utf-8")
    assert ambulance_route(network, "entry", "exit") == ["entry", "short", "exit"]
    assert ambulance_route(network, "entry", "exit", closed_edges={"short"}) == ["entry", "long", "exit"]
    with pytest.raises(ValueError, match="No open ambulance route"):
        ambulance_route(network, "entry", "exit", closed_edges={"short", "long"})


def test_priority_excludes_stopped_blocked_and_served_requests() -> None:
    class Vehicles:
        distances = {"ambulance.west": (1, 40), "ambulance.north": (0, 10), "ambulance.stopped": (0, 0),
                     "ambulance.distant": (0, 340), "car": (0, 0)}

        def getIDList(self):
            return self.distances

        def isStopped(self, vehicle_id):
            return vehicle_id == "ambulance.stopped"

        def getAllowedSpeed(self, vehicle_id):
            return 10

        def getNextTLS(self, vehicle_id):
            index, distance = self.distances[vehicle_id]
            return [("nw", index, distance, "r")]

    vehicles = Vehicles()
    approaches = ("north", "west")
    assert priority_request(vehicles, "nw", approaches, set(), set()).vehicle_id == "ambulance.north"
    assert priority_request(vehicles, "nw", approaches, set(), {"north"}).vehicle_id == "ambulance.west"
    assert priority_request(vehicles, "nw", approaches, {"ambulance.west"}, {"north"}) is None


def test_ambulance_uses_bounded_priority_at_both_intersections(tmp_path: Path) -> None:
    on, off = tmp_path / "on", tmp_path / "off"
    enabled = run_experiment(Experiment("adaptive", 42, 300, scenario="grid", profile="emergency"), on)
    disabled = run_experiment(Experiment("adaptive", 42, 300, scenario="grid", profile="emergency", no_priority=True), off)
    assert (on / "demand.rou.xml").read_bytes() == (off / "demand.rou.xml").read_bytes()
    assert enabled["emergency_status"] == disabled["emergency_status"] == "completed"
    assert enabled["emergency_travel_seconds"] < disabled["emergency_travel_seconds"]
    assert enabled["collision_vehicle_events"] == disabled["collision_vehicle_events"] == 0
    assert enabled["completed_trips"] > 0 and disabled["completed_trips"] > 0
    with (on / "decisions.csv").open(newline="", encoding="utf-8") as file:
        decisions = list(csv.DictReader(file))
    for junction in ("nw", "ne"):
        phases = [row for row in decisions if row["junction"] == junction]
        start = next(index for index, row in enumerate(phases) if "Emergency priority" in row["reason"])
        assert [int(row["expected_duration_seconds"]) for row in phases[start:start + 6]] == [15, 4, 2, 55, 4, 2]
        assert "Emergency priority" not in phases[start + 6]["reason"]
    assert "Emergency priority" not in (off / "decisions.csv").read_text(encoding="utf-8")
