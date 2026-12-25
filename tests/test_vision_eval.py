import json
from pathlib import Path

import pytest

from axion.vision_eval import evaluate


@pytest.fixture
def evaluation_files(tmp_path: Path) -> tuple[Path, Path, Path]:
    run = tmp_path / "tracking"
    run.mkdir()
    (run / "vision.json").write_text(json.dumps({
        "source": "recorded_video", "video_sha256": "a" * 64,
        "video_frames_per_second": 30, "frames": 360,
        "frame_size_pixels": [101, 101],
        "tracking": {"line_pixels": [[50, 70], [50, 100]]},
        "processing_frames_per_second": 40,
    }))
    (run / "crossings.csv").write_text("time_seconds\n4.99\n5\n6.5\n7\n")
    observations = tmp_path / "observations.csv"
    observations.write_text(
        "source,junction,time_seconds,approach,queued\n"
        "recorded_video,demo,7,south,4\nrecorded_video,demo,9,north,2\n"
    )
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({
        "video_sha256": "a" * 64, "junction": "demo", "track_line": [[0.5, 0.7], [0.5, 1]],
        "crossing_window": {"start_seconds": 5, "end_seconds": 7, "count": 1},
        "queue_samples": [
            {"time_seconds": 7, "approach": "south", "count": 3},
            {"time_seconds": 9, "approach": "north", "count": 4},
        ],
    }))
    return run, observations, labels


def test_evaluation_scores_half_open_window_and_queue_mae(evaluation_files) -> None:
    score = evaluate(*evaluation_files)
    assert score["predicted_crossings"] == 2
    assert score["absolute_crossing_count_error"] == 1
    assert score["relative_crossing_count_error"] == 1
    assert score["queue_mean_absolute_error"] == 1.5


def test_evaluation_rejects_incomplete_replay(evaluation_files) -> None:
    _, observations, _ = evaluation_files
    observations.write_text("source,junction,time_seconds,approach,queued\nrecorded_video,demo,7,south,4\n")
    with pytest.raises(ValueError, match="all labeled queue samples"):
        evaluate(*evaluation_files)
