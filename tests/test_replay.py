import csv
import json
from pathlib import Path

import pytest

pytest.importorskip("cv2")
pytest.importorskip("numpy")

from axion.replay import load_calibration, replay


def test_replay_counts_stopped_tracks_and_resets_after_gap(tmp_path: Path) -> None:
    run = tmp_path / "recording"
    run.mkdir()
    (run / "vision.json").write_text(json.dumps({
        "source": "recorded_video", "tracking": {"algorithm": "ByteTrack"},
        "frames": 5, "video_frames_per_second": 2, "frame_size_pixels": [100, 100],
    }))
    (run / "tracks.csv").write_text(
        "frame,track_id,confidence,x,y,width,height\n"
        "0,1,0.8,20,20,10,10\n"
        "1,1,0.8,20,20,10,10\n"
        "2,1,0.8,20,20,10,10\n"
        "2,2,0.6,30,20,10,10\n"
        "2,3,0.9,30,70,10,10\n"
        "4,1,0.8,20,20,10,10\n",
    )
    config = tmp_path / "calibration.json"
    config.write_text(json.dumps({
        "junction": "demo",
        "lanes": [{
            "approach": "north", "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]],
            "stop_line": [[0, 0.5], [1, 0.5]], "direction": [0, 1],
        }],
    }))
    output = tmp_path / "output"
    assert replay(run, load_calibration(config), output) == 3
    with (output / "observations.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert [int(row["vehicles"]) for row in rows] == [1, 2, 1]
    assert [int(row["queued"]) for row in rows] == [0, 1, 0]
    assert [float(row["wait_seconds"]) for row in rows] == [0, 1, 0]
    assert [int(row["arrivals"]) for row in rows] == [0, 1, 1]
    assert float(rows[1]["quality"]) == pytest.approx(0.7)
    assert all(row["source"] == "recorded_video" for row in rows)


def test_calibration_rejects_direction_parallel_to_stop_line(tmp_path: Path) -> None:
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps({
        "junction": "demo",
        "lanes": [{
            "approach": "north", "polygon": [[0, 0], [1, 0], [1, 1]],
            "stop_line": [[0, 0.5], [1, 0.5]], "direction": [1, 0],
        }],
    }))
    with pytest.raises(ValueError, match="direction must cross"):
        load_calibration(path)
