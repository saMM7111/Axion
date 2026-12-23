import pytest

from axion.control import Observation, Timing, choose_split


def test_queue_allocation_stays_within_the_signal_budget() -> None:
    timing = Timing()
    observations = [
        Observation(82, "junction", "north", queued=100),
        Observation(82, "junction", "east", queued=1),
    ]
    split = choose_split("queue", observations, timing, None)
    assert (split.north_south, split.east_west) == (55, 15)
    assert "bounded" in split.reason.lower()


@pytest.mark.parametrize("controller", ["queue", "adaptive"])
def test_no_demand_or_equal_demand_allocates_equal_green(controller: str) -> None:
    for queue in (0, 10):
        observations = [
            Observation(0, "junction", approach, queued=queue) for approach in ("north", "west")
        ]
        split = choose_split(controller, observations, Timing(), None)
        assert (split.north_south, split.east_west) == (35, 35)


def test_adaptive_reacts_to_wait_arrivals_and_priority_and_smooths_changes() -> None:
    observations = [
        Observation(82, "junction", "north", queued=4, arrivals=1),
        Observation(82, "junction", "east", queued=4, wait_seconds=60, arrivals=5, priority=1),
    ]
    timing = Timing()
    queue = choose_split("queue", observations, timing, None)
    adaptive = choose_split("adaptive", observations, timing, None)
    smoothed = choose_split("adaptive", observations, timing, 45)
    assert adaptive.east_west > smoothed.east_west > queue.east_west
    assert "prior cycle" in smoothed.reason


@pytest.mark.parametrize(
    "limits", [{"green_budget": 29}, {"max_green": 34}, {"max_non_green": 46}, {"yellow": 0}]
)
def test_infeasible_timings_are_rejected(limits: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        Timing(**limits)
