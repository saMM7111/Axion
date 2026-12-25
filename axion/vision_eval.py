"""Score a tracked video replay against a small set of manual labels."""

import argparse
import csv
import json
import logging
from math import isclose, isfinite
from pathlib import Path
from statistics import mean

from .logging import configure_console_logging

logger = logging.getLogger(__name__)


def evaluate(run: Path, observations: Path, label_path: Path) -> dict:
    metadata = json.loads((run / "vision.json").read_text(encoding="utf-8"))
    labels = json.loads(label_path.read_text(encoding="utf-8"))
    if metadata["source"] != "recorded_video" or metadata["video_sha256"] != labels["video_sha256"].lower():
        raise ValueError("Labels belong to a different video")
    width, height = metadata["frame_size_pixels"]
    expected_line = [(x * (width - 1), y * (height - 1)) for x, y in labels["track_line"]]
    observed_line = metadata["tracking"]["line_pixels"]
    if len(expected_line) != 2 or len(observed_line) != 2 or not all(
        isclose(ex, ox) and isclose(ey, oy)
        for (ex, ey), (ox, oy) in zip(expected_line, observed_line, strict=True)
    ):
        raise ValueError("Tracking must use the counting line specified by the labels")

    window = labels["crossing_window"]
    start, end, expected_crossings = (window[key] for key in ("start_seconds", "end_seconds", "count"))
    fps = metadata["video_frames_per_second"]
    frames = metadata["frames"]
    if (
        not isfinite(fps) or fps <= 0 or not 0 <= start < end <= frames / fps
        or type(expected_crossings) is not int or expected_crossings < 0
    ):
        raise ValueError("Crossing label window is invalid or falls outside the tracked clip")
    with (run / "crossings.csv").open(encoding="utf-8", newline="") as file:
        predicted_crossings = sum(
            start <= float(row["time_seconds"]) < end for row in csv.DictReader(file)
        )

    expected_queues = {}
    for sample in labels["queue_samples"]:
        key = sample["time_seconds"], sample["approach"]
        count = sample["count"]
        if key in expected_queues or type(count) is not int or count < 0:
            raise ValueError("Queue labels must be nonnegative and unique per approach and time")
        expected_queues[key] = count
    if not expected_queues:
        raise ValueError("At least one queue sample is required")

    predicted_queues = {}
    with observations.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            key = int(row["time_seconds"]), row["approach"]
            if row["source"] != "recorded_video" or row["junction"] != labels["junction"]:
                raise ValueError("Expected recorded observations for the labeled junction")
            if key in expected_queues:
                if key in predicted_queues:
                    raise ValueError("Replay contains duplicate observations for a label")
                predicted_queues[key] = int(row["queued"])
    if predicted_queues.keys() != expected_queues.keys():
        raise ValueError("Replay does not include all labeled queue samples")

    crossing_error = abs(predicted_crossings - expected_crossings)
    return {
        "junction": labels["junction"],
        "expected_crossings": expected_crossings,
        "predicted_crossings": predicted_crossings,
        "absolute_crossing_count_error": crossing_error,
        "relative_crossing_count_error": crossing_error / expected_crossings if expected_crossings else None,
        "queue_samples": [
            {"time_seconds": time, "approach": approach, "label_count": count,
             "estimate": predicted_queues[time, approach]}
            for (time, approach), count in expected_queues.items()
        ],
        "queue_mean_absolute_error": mean(
            abs(predicted_queues[key] - count) for key, count in expected_queues.items()
        ),
        "processing_frames_per_second": metadata["processing_frames_per_second"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path, help="Completed tracking run")
    parser.add_argument("--observations", required=True, type=Path, help="Replayed observations.csv")
    parser.add_argument("--labels", required=True, type=Path)
    args = parser.parse_args()
    configure_console_logging()
    try:
        print(json.dumps(evaluate(args.run, args.observations, args.labels), indent=2))
    except (OSError, ValueError, TypeError, KeyError):
        logger.exception("Vision evaluation failed", extra={"event": "vision_evaluation_failed"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
