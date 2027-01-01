import csv
from pathlib import Path

import pytest

from axion.control import Observation
from axion.sensors import OUTAGE_BEGIN, OUTAGE_END, SENSOR_FAULTS, SensorMonitor
from axion.simulation import Experiment, run_experiment


@pytest.mark.parametrize("fault", SENSOR_FAULTS)
def test_fault_detection_and_stable_recovery(fault: str) -> None:
    monitor = SensorMonitor(fault)
    for second in range(1, OUTAGE_END + 5):
        reading = Observation(second, "nw", "north", vehicles=1, queued=1, quality=1)
        accepted = monitor.read(second, (reading,))
        assert accepted == (second < OUTAGE_BEGIN or second >= OUTAGE_END + 4)
    expected = [(OUTAGE_BEGIN, "fallback")] if fault == "timeout" else [
        (OUTAGE_BEGIN, "degraded"), (OUTAGE_BEGIN + 2, "fallback"),
    ]
    assert [(event.time_seconds, event.mode) for event in monitor.events] == [
        *expected, (OUTAGE_END, "recovering"), (OUTAGE_END + 4, "normal"),
    ]
    assert all(event.reason for event in monitor.events)


def test_real_outage_keeps_clearances_and_resumes_adaptive_control(tmp_path: Path) -> None:
    fallback, stale = tmp_path / "fallback", tmp_path / "stale"
    snapshots = []
    result = run_experiment(Experiment("adaptive", 42, 250, scenario="grid", profile="outage"),
                            fallback, on_step=snapshots.append)
    control = run_experiment(Experiment("adaptive", 42, 250, scenario="grid", profile="outage", no_fallback=True), stale)
    assert (fallback / "demand.rou.xml").read_bytes() == (stale / "demand.rou.xml").read_bytes()
    assert result["sensor_fallback_enabled"] and not control["sensor_fallback_enabled"]
    assert result["sensor_detection_seconds"] == 0
    assert result["sensor_fallback_applied_seconds"] == 22
    assert result["sensor_recovery_seconds"] == 4
    assert result["collision_vehicle_events"] == control["collision_vehicle_events"] == 0
    start = next(item for item in snapshots if item.time_seconds == 62)
    northwest = next(junction for junction in start.junctions if junction.junction == "nw")
    assert northwest.sensor.mode == "fallback"
    with (fallback / "decisions.csv").open(newline="", encoding="utf-8") as file:
        decisions = [row for row in csv.DictReader(file) if row["junction"] == "nw"]
    first_fallback = next(index for index, row in enumerate(decisions) if row["reason"].startswith("Sensor fallback"))
    assert decisions[first_fallback]["time_seconds"] == "82"
    cycle = decisions[first_fallback:first_fallback + 6]
    assert [int(row["expected_duration_seconds"]) for row in cycle] == [35, 4, 2, 35, 4, 2]
    assert "Sensor fallback" not in decisions[first_fallback + 6]["reason"]
    assert "Sensor fallback" not in (stale / "decisions.csv").read_text(encoding="utf-8")
