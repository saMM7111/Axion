"""Two-direction signal policies for the simulated four-way junction."""

from dataclasses import dataclass

CUSTOM_CONTROLLERS = ("queue", "adaptive")
NORTH_SOUTH = {"north", "south"}


@dataclass(frozen=True)
class Observation:
    time_seconds: int
    junction: str
    approach: str
    vehicles: int = 0
    queued: int = 0
    wait_seconds: float = 0
    arrivals: int = 0
    priority: float = 0
    source: str = "sumo"
    age_seconds: float = 0
    quality: float = 1


@dataclass(frozen=True)
class Timing:
    green_budget: int = 70
    min_green: int = 15
    max_green: int = 55
    yellow: int = 4
    all_red: int = 2
    max_non_green: int = 67

    def __post_init__(self) -> None:
        if min(self.min_green, self.yellow, self.all_red) < 1:
            raise ValueError("Minimum green, yellow and all-red must be positive")
        if self.minimum_split > self.green_budget // 2:
            raise ValueError("Green budget cannot satisfy minimum green, maximum green and red limits")

    @property
    def minimum_split(self) -> int:
        max_green = min(self.max_green, self.max_non_green - 2 * (self.yellow + self.all_red))
        return max(self.min_green, self.green_budget - max_green)


@dataclass(frozen=True)
class GreenSplit:
    north_south: int
    east_west: int
    reason: str


def choose_split(
    controller: str,
    observations: list[Observation],
    timing: Timing,
    previous_north_south: int | None,
    downstream: tuple[float, float] = (0.0, 0.0),
) -> GreenSplit:
    if controller not in CUSTOM_CONTROLLERS:
        raise ValueError(f"Unknown split controller {controller}")
    north_south = [obs for obs in observations if obs.approach in NORTH_SOUTH]
    features = {"queued": 1.0}
    if controller == "adaptive":
        features = {"queued": 0.45, "wait_seconds": 0.30, "arrivals": 0.20, "priority": 0.05}

    score = 0.0
    active_weight = 0.0
    contributions = []
    for feature, weight in features.items():
        total = sum(getattr(obs, feature) for obs in observations)
        if total > 0:
            share = sum(getattr(obs, feature) for obs in north_south) / total
            score += weight * share
            active_weight += weight
            contributions.append(f"{feature.replace('_', ' ')} north–south share {share:.0%}")

    target = timing.green_budget * (score / active_weight if active_weight else 0.5)
    reason = ", ".join(contributions) if contributions else "No observed demand. Balanced split"
    if controller == "adaptive" and previous_north_south is not None and active_weight:
        target = 0.65 * target + 0.35 * previous_north_south
        reason += ". Smoothed against the prior cycle"
    if controller == "adaptive" and max(downstream) > 0.45:
        before_pressure = round(target)
        north_capacity, east_capacity = (max(0.2, 1 - max(0, occupancy - 0.45) * 4) for occupancy in downstream)
        north_demand = target * north_capacity
        east_demand = (timing.green_budget - target) * east_capacity
        target = timing.green_budget * north_demand / (north_demand + east_demand)
        reason += (f". Downstream occupancy N–S {downstream[0]:.0%}, E–W {downstream[1]:.0%} "
                   f"adjusted the N–S target from {before_pressure} to {round(target)} s")
    minimum = timing.minimum_split
    maximum = timing.green_budget - minimum
    bounded = min(max(round(target), minimum), maximum)
    if bounded != round(target):
        reason += ". Bounded by the configured signal timing"
    return GreenSplit(bounded, timing.green_budget - bounded, reason)


def make_cycle(
    ordered_approaches: tuple[str, ...], split: GreenSplit, timing: Timing
) -> tuple[tuple[str, str, int], ...]:
    north_green = "".join("G" if approach in NORTH_SOUTH else "r" for approach in ordered_approaches)
    east_green = "".join("r" if approach in NORTH_SOUTH else "G" for approach in ordered_approaches)
    all_red = "r" * len(ordered_approaches)
    return (
        ("north_south_green", north_green, split.north_south),
        ("north_south_yellow", north_green.replace("G", "y"), timing.yellow),
        ("all_red", all_red, timing.all_red),
        ("east_west_green", east_green, split.east_west),
        ("east_west_yellow", east_green.replace("G", "y"), timing.yellow),
        ("all_red", all_red, timing.all_red),
    )
