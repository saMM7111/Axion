"""Decode recorded video and detect vehicles with the released YOLOX-Tiny model."""

import argparse
import csv
import json
import logging
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import file_digest
from math import isfinite
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from .logging import configure_console_logging
from .tracking import RECOVERY_CONFIDENCE, ByteTrack, CrossingCounter, TrackLine

INPUT_SIZE = 416
MODEL_SHA256 = "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"
VEHICLES = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
logger = logging.getLogger("axion.vision")


@dataclass(frozen=True)
class Detection:
    label: str
    confidence: float
    box: tuple[float, float, float, float]


class TrackRecorder:
    def __init__(
        self, files: ExitStack, output: Path, line: TrackLine, width: int, height: int, fps: float
    ) -> None:
        self.output = output
        self.width = width
        self.height = height
        self.fps = fps
        self.line = line.pixels(width, height)
        self.tracker = ByteTrack(fps)
        self.counter = CrossingCounter(*self.line)
        self.labels: dict[int, Counter[str]] = {}
        self.counts: Counter[str] = Counter()
        self.sample: list[tuple[int, Detection]] = []
        self.sample_frame = 0
        tracks_file = files.enter_context((output / "tracks.csv").open("w", encoding="utf-8", newline=""))
        crossings_file = files.enter_context(
            (output / "crossings.csv").open("w", encoding="utf-8", newline="")
        )
        self.tracks = csv.writer(tracks_file)
        self.crossings = csv.writer(crossings_file)
        self.tracks.writerow(["frame", "time_seconds", "track_id", "class", "confidence", "x", "y", "width", "height"])
        self.crossings.writerow(["frame", "time_seconds", "track_id", "class", "direction"])

    def record(self, frame_index: int, candidates: list[Detection]) -> None:
        boxes = np.array([(*item.box, item.confidence) for item in candidates], dtype=float).reshape(-1, 5)
        matched = self.tracker.update(boxes, (self.height, self.width))
        timestamp = frame_index / self.fps
        frame_tracks = []
        for track_id, index in matched:
            detection = candidates[index]
            votes = self.labels.setdefault(track_id, Counter())
            votes[detection.label] += 1
            label = votes.most_common(1)[0][0]
            self.tracks.writerow([frame_index, timestamp, track_id, label, detection.confidence, *detection.box])
            x, y, width, height = detection.box
            direction = self.counter.update(track_id, (x + width / 2, y + height))
            if direction:
                self.counts[label] += 1
                self.crossings.writerow([frame_index, timestamp, track_id, label, direction])
            frame_tracks.append((track_id, Detection(label, detection.confidence, detection.box)))
        if len(frame_tracks) > len(self.sample):
            self.sample_frame, self.sample = frame_index, frame_tracks

    def finish(self) -> dict:
        # Render overlay geometry without retaining footage or identifiable image content.
        sample = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        start, end = (tuple(map(round, point)) for point in self.line)
        cv2.line(sample, start, end, (255, 210, 0), 2)
        for track_id, detection in self.sample:
            x, y, width, height = detection.box
            corner = round(x), round(y)
            cv2.rectangle(sample, corner, (round(x + width), round(y + height)), (130, 240, 85), 2)
            cv2.putText(
                sample, f"{track_id} {detection.label}", (corner[0], max(12, corner[1] - 4)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (130, 240, 85), 1, cv2.LINE_AA,
            )
        if not cv2.imwrite(str(self.output / "tracks.png"), sample):
            raise OSError("Could not write annotated track sample")
        return {
            "algorithm": "ByteTrack",
            "line_pixels": self.line,
            "distinct_track_ids": len(self.labels),
            "crossings_per_class": dict(self.counts),
            "annotated_frame": self.sample_frame,
        }


class VehicleDetector:
    def __init__(self, model: Path) -> None:
        with model.open("rb") as file:
            if file_digest(file, "sha256").hexdigest() != MODEL_SHA256:
                raise ValueError("Model hash does not match the released YOLOX-Tiny ONNX graph")
        self.network = cv2.dnn.readNetFromONNX(str(model))

    def detect(self, frame: np.ndarray, confidence: float) -> list[Detection]:
        height, width = frame.shape[:2]
        scale = INPUT_SIZE / max(height, width)
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), 114, dtype=np.uint8)
        canvas[:size[1], :size[0]] = cv2.resize(frame, size, interpolation=cv2.INTER_LINEAR)
        self.network.setInput(cv2.dnn.blobFromImage(canvas))
        return decode_detections(self.network.forward(), width, height, scale, confidence)


def make_grid() -> tuple[np.ndarray, np.ndarray]:
    grids = []
    strides = []
    for stride in (8, 16, 32):
        length = INPUT_SIZE // stride
        rows, columns = np.indices((length, length))
        grids.append(np.column_stack((columns.ravel(), rows.ravel())))
        strides.append(np.full((length**2, 1), stride))
    return np.concatenate(grids), np.concatenate(strides)


GRID, STRIDES = make_grid()


def decode_detections(
    output: np.ndarray, width: int, height: int, scale: float, confidence: float
) -> list[Detection]:
    if output.shape != (1, len(GRID), 85) or not np.isfinite(output).all():
        raise ValueError("Unexpected YOLOX-Tiny inference tensor")

    predictions = output[0]
    classes = predictions[:, 5:].argmax(axis=1)
    scores = predictions[:, 4] * predictions[np.arange(len(predictions)), 5 + classes]
    selected = np.flatnonzero((scores >= confidence) & np.isin(classes, list(VEHICLES)))
    raw = predictions[selected]
    center = (raw[:, :2] + GRID[selected]) * STRIDES[selected] / scale
    half_size = np.exp(raw[:, 2:4]) * STRIDES[selected] / (2 * scale)
    start = np.clip(center - half_size, 0, (width, height))
    end = np.clip(center + half_size, 0, (width, height))
    xywh = np.concatenate((start, end - start), axis=1)
    valid = np.flatnonzero((xywh[:, 2:] > 0).all(axis=1))
    boxes = xywh[valid].tolist()
    anchors = selected[valid]
    kept = cv2.dnn.NMSBoxes(boxes, scores[anchors].tolist(), confidence, 0.45)
    return [
        Detection(VEHICLES[int(classes[anchors[i]])], float(scores[anchors[i]]), tuple(boxes[i]))
        for i in np.asarray(kept, dtype=int).ravel()
    ]


def inspect_video(
    video: Path, model: Path, output: Path, max_frames: int, confidence: float,
    track_line: TrackLine | None = None,
) -> dict:
    if not video.is_file():
        raise ValueError("Video must be a local file")
    if max_frames < 1 or not 0 < confidence <= 1:
        raise ValueError("Frame limit and confidence are out of range")
    with video.open("rb") as source:
        video_sha256 = file_digest(source, "sha256").hexdigest()
    detector = VehicleDetector(model)
    capture = cv2.VideoCapture(str(video), cv2.CAP_FFMPEG)
    counts: Counter[str] = Counter()
    frame_count = 0
    recorder = None
    detector_threshold = min(confidence, RECOVERY_CONFIDENCE) if track_line else confidence
    started = perf_counter()
    try:
        if not capture.isOpened():
            raise ValueError("OpenCV could not open the video")
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not isfinite(fps) or fps <= 0:
            raise ValueError("Video frame rate is unavailable")
        output.mkdir(parents=True, exist_ok=False)
        with ExitStack() as files:
            file = files.enter_context((output / "detections.csv").open("w", encoding="utf-8", newline=""))
            writer = csv.writer(file)
            writer.writerow(["frame", "time_seconds", "class", "confidence", "x", "y", "width", "height"])
            for frame_index in range(max_frames):
                ok, frame = capture.read()
                if not ok:
                    break
                frame_count += 1
                height, width = frame.shape[:2]
                candidates = detector.detect(frame, detector_threshold)
                for detection in candidates:
                    if detection.confidence <= confidence:
                        continue
                    counts[detection.label] += 1
                    writer.writerow([
                        frame_index, frame_index / fps, detection.label,
                        detection.confidence, *detection.box,
                    ])
                if track_line is not None:
                    if recorder is None:
                        recorder = TrackRecorder(files, output, track_line, width, height, fps)
                    if (width, height) != (recorder.width, recorder.height):
                        raise ValueError("Tracking requires a constant video frame size")
                    recorder.record(frame_index, candidates)
    finally:
        capture.release()
    if not frame_count:
        raise ValueError("OpenCV did not decode any frames")

    result = {
        "source": "recorded_video",
        "video_sha256": video_sha256,
        "model": "YOLOX-Tiny 0.1.1rc0",
        "model_sha256": MODEL_SHA256,
        "opencv_version": cv2.__version__,
        "frames": frame_count,
        "video_frames_per_second": fps,
        "frame_size_pixels": [width, height],
        "confidence_threshold": confidence,
        "processing_frames_per_second": frame_count / (perf_counter() - started),
        "detections_per_class": dict(counts),
    }
    if recorder is not None:
        result["tracking"] = recorder.finish()
    manifest = output / "vision.json.tmp"
    manifest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    manifest.replace(output / "vision.json")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--frames", default=30, type=int)
    parser.add_argument("--confidence", default=0.25, type=float)
    parser.add_argument(
        "--track-line", type=float, nargs=4, metavar=("X1", "Y1", "X2", "Y2"),
        help="Enable ByteTrack and count crossings along this normalized line segment",
    )
    args = parser.parse_args()
    configure_console_logging()
    try:
        track_line = None
        if args.track_line is not None:
            x1, y1, x2, y2 = args.track_line
            track_line = TrackLine((x1, y1), (x2, y2))
        result = inspect_video(args.video, args.model, args.output, args.frames, args.confidence, track_line)
    except (OSError, ValueError, cv2.error):
        logger.exception("Video inspection failed", extra={"event": "video_failed"})
        return 1
    logger.info(
        "Processed %s recorded video frames", result["frames"], extra={"event": "video_completed"}
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
