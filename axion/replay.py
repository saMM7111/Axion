"""Replay recorded video tracks as traffic observations."""

import argparse
import csv
import json
import logging
from collections import Counter, deque
from dataclasses import asdict, dataclass, fields
from itertools import groupby
from math import floor, hypot, isfinite
from pathlib import Path

import cv2
import numpy as np

from .control import Observation
from .logging import configure_console_logging

logger = logging.getLogger("axion.replay")


def point(value: list, lower: float = 0) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2 or not all(
        type(item) in (int, float) and lower <= item <= 1 for item in value
    ):
        raise ValueError("Expected two normalized coordinates")
    return tuple(value)


@dataclass(frozen=True)
class Lane:
    approach: str
    polygon: np.ndarray
    stop_start: tuple[float, float]
    stop_vector: tuple[float, float]
    travel_cross: float

    def upstream(self, location: tuple[float, float]) -> bool:
        x, y = location[0] - self.stop_start[0], location[1] - self.stop_start[1]
        dx, dy = self.stop_vector
        return (dx * y - dy * x) * self.travel_cross <= 0


@dataclass(frozen=True)
class Calibration:
    junction: str
    lanes: tuple[Lane, ...]
    stationary_radius: float
    min_stopped_seconds: float
    max_gap_seconds: float


def load_calibration(path: Path) -> Calibration:
    with path.open(encoding="utf-8") as file:
        data = json.load(file)
    junction = data["junction"]
    if not isinstance(junction, str) or not junction.strip():
        raise ValueError("Calibration requires a junction name")
    lanes = []
    for item in data["lanes"]:
        approach = item["approach"]
        if approach not in ("north", "east", "south", "west"):
            raise ValueError("Lane approach must be north, east, south or west")
        polygon = np.array([point(p) for p in item["polygon"]], dtype=np.float32)
        if len(polygon) < 3 or cv2.contourArea(polygon) == 0:
            raise ValueError("Lane polygons must enclose an area")
        polygon.setflags(write=False)
        start, end = (point(p) for p in item["stop_line"])
        direction = point(item["direction"], lower=-1)
        dx, dy = end[0] - start[0], end[1] - start[1]
        travel_cross = dx * direction[1] - dy * direction[0]
        if abs(travel_cross) < 1e-9:
            raise ValueError("Lane direction must cross a nonzero stop line")
        lanes.append(Lane(approach, polygon, start, (dx, dy), travel_cross))
    if not lanes:
        raise ValueError("Calibration requires at least one lane")
    options = (
        data.get("stationary_radius", 0.01), data.get("min_stopped_seconds", 1.0),
        data.get("max_gap_seconds", 0.5),
    )
    if any(type(value) not in (float, int) or not isfinite(value) or value <= 0 for value in options):
        raise ValueError("Stationary radius, stopped duration and maximum gap must be positive")
    return Calibration(junction, tuple(lanes), *options)


@dataclass(frozen=True)
class Position:
    lane: int
    anchor: tuple[float, float]
    since: float
    seen: float


def replay(run: Path, calibration: Calibration, output: Path) -> int:
    metadata = json.loads((run / "vision.json").read_text(encoding="utf-8"))
    fps = metadata["video_frames_per_second"]
    frame_count = metadata["frames"]
    width, height = metadata["frame_size_pixels"]
    if (
        metadata.get("source") != "recorded_video" or not metadata.get("tracking")
        or not isfinite(fps) or fps <= 0 or type(frame_count) is not int or frame_count < 1
        or type(width) is not int or type(height) is not int or min(width, height) <= 1
    ):
        raise ValueError("Expected metadata from a completed tracked video")

    approaches = sorted({lane.approach for lane in calibration.lanes})
    arrivals = {approach: deque() for approach in approaches}
    entered: set[tuple[int, str]] = set()
    positions: dict[int, Position] = {}
    sample_count = 0
    sample_second = 0
    output.mkdir(parents=True, exist_ok=False)
    with (
        (run / "tracks.csv").open(encoding="utf-8", newline="") as source,
        (output / "observations.csv.tmp").open("w", encoding="utf-8", newline="") as target,
    ):
        groups = groupby(csv.DictReader(source), key=lambda row: int(row["frame"]))
        next_group = next(groups, None)
        writer = csv.DictWriter(target, [field.name for field in fields(Observation)])
        writer.writeheader()
        for frame in range(frame_count):
            timestamp = frame / fps
            vehicles: Counter[str] = Counter()
            queued: Counter[str] = Counter()
            wait: Counter[str] = Counter()
            confidence: Counter[str] = Counter()
            if next_group is not None and next_group[0] < frame:
                raise ValueError("Track rows must be ordered by frame")
            rows = () if next_group is None or next_group[0] != frame else next_group[1]
            frame_ids = set()
            for row in rows:
                track_id = int(row["track_id"])
                if track_id in frame_ids or track_id < 1:
                    raise ValueError("Duplicate or invalid track ID in frame")
                frame_ids.add(track_id)
                x, y, w, h, score = (float(row[key]) for key in ("x", "y", "width", "height", "confidence"))
                if not all(isfinite(v) for v in (x, y, w, h, score)) or min(w, h) <= 0 or not 0 <= score <= 1:
                    raise ValueError("Invalid track bounds or confidence")
                location = min(1, (x + w / 2) / (width - 1)), min(1, (y + h) / (height - 1))
                matched = [
                    (i, lane) for i, lane in enumerate(calibration.lanes)
                    if cv2.pointPolygonTest(lane.polygon, location, False) >= 0
                ]
                if len(matched) != 1 or not matched[0][1].upstream(location):
                    positions.pop(track_id, None)
                    continue
                index, lane = matched[0]
                approach = lane.approach
                vehicles[approach] += 1
                confidence[approach] += score
                if (track_id, approach) not in entered:
                    entered.add((track_id, approach))
                    if frame:
                        arrivals[approach].append(timestamp)
                previous = positions.get(track_id)
                if (
                    previous is None or previous.lane != index
                    or timestamp - previous.seen > calibration.max_gap_seconds
                    or hypot(location[0] - previous.anchor[0], location[1] - previous.anchor[1])
                    > calibration.stationary_radius
                ):
                    previous = Position(index, location, timestamp, timestamp)
                positions[track_id] = Position(index, previous.anchor, previous.since, timestamp)
                stopped = timestamp - previous.since
                if stopped >= calibration.min_stopped_seconds:
                    queued[approach] += 1
                    wait[approach] += stopped
            if next_group is not None and next_group[0] == frame:
                next_group = next(groups, None)

            while floor(sample_second * fps) == frame and sample_second <= (frame_count - 1) / fps:
                for approach in approaches:
                    recent = arrivals[approach]
                    while recent and recent[0] <= sample_second - 15:
                        recent.popleft()
                    observation = Observation(
                        sample_second, calibration.junction, approach, vehicles[approach],
                        queued[approach], wait[approach], len(recent), source="recorded_video",
                        age_seconds=sample_second - timestamp,
                        quality=confidence[approach] / vehicles[approach] if vehicles[approach] else 0,
                    )
                    writer.writerow(asdict(observation))
                    sample_count += 1
                sample_second += 1
        if next_group is not None:
            raise ValueError("Track frame is outside the recorded video")

    (output / "observations.csv.tmp").replace(output / "observations.csv")
    return sample_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, help="Completed tracked video output")
    parser.add_argument("--calibration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    configure_console_logging()
    try:
        count = replay(args.run, load_calibration(args.calibration), args.output)
    except (OSError, ValueError, KeyError, TypeError, cv2.error):
        logger.exception("Video replay failed", extra={"event": "replay_failed"})
        return 1
    logger.info("Replayed %s recorded video observations", count, extra={"event": "replay_completed"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
