"""ByteTrack association and finite-segment crossing counts."""

from dataclasses import dataclass
from math import hypot

import numpy as np
from cjm_byte_track.core import BYTETracker
from cjm_byte_track.matching import box_iou_batch, linear_assignment

Point = tuple[float, float]
TRACK_CONFIDENCE = 0.25
RECOVERY_CONFIDENCE = 0.1


@dataclass(frozen=True)
class TrackLine:
    start: Point
    end: Point

    def __post_init__(self) -> None:
        if not all(0 <= coordinate <= 1 for coordinate in (*self.start, *self.end)):
            raise ValueError("Track line endpoints must be between 0 and 1")
        if self.start == self.end:
            raise ValueError("Track line endpoints must differ")

    def pixels(self, width: int, height: int) -> tuple[Point, Point]:
        start = self.start[0] * (width - 1), self.start[1] * (height - 1)
        end = self.end[0] * (width - 1), self.end[1] * (height - 1)
        return start, end


class ByteTrack:
    def __init__(self, fps: float) -> None:
        self.tracker = BYTETracker(track_thresh=TRACK_CONFIDENCE, frame_rate=fps)

    def update(self, candidates: np.ndarray, frame_size: tuple[int, int]) -> list[tuple[int, int]]:
        boxes = candidates.copy()
        boxes[:, 2:4] += boxes[:, :2]
        tracks = self.tracker.update(boxes, frame_size, frame_size)
        if not tracks or not len(boxes):
            return []
        iou = box_iou_batch(np.array([track.tlbr for track in tracks]), boxes[:, :4])
        matches, _, _ = linear_assignment(1 - iou, thresh=0.7)
        return sorted((tracks[i].track_id, int(j)) for i, j in matches)


class CrossingCounter:
    def __init__(self, start: Point, end: Point) -> None:
        self.start = start
        self.dx = end[0] - start[0]
        self.dy = end[1] - start[1]
        self.length = hypot(self.dx, self.dy)
        if not self.length:
            raise ValueError("Track line has zero length in this video")
        self.previous: dict[int, tuple[float, float]] = {}
        self.counted: set[int] = set()

    def update(self, track_id: int, point: Point) -> str | None:
        if track_id in self.counted:
            return None
        x, y = point[0] - self.start[0], point[1] - self.start[1]
        distance = (self.dx * y - self.dy * x) / self.length
        if abs(distance) <= 2:
            return None
        projection = (self.dx * x + self.dy * y) / self.length
        previous = self.previous.get(track_id)
        self.previous[track_id] = (distance, projection)
        if previous is None or previous[0] * distance > 0:
            return None
        previous_distance, previous_projection = previous
        ratio = previous_distance / (previous_distance - distance)
        intersection = previous_projection + ratio * (projection - previous_projection)
        if not 0 <= intersection <= self.length:
            return None
        self.counted.add(track_id)
        self.previous.pop(track_id)
        return "negative_to_positive" if distance > 0 else "positive_to_negative"
