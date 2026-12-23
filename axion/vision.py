"""Decode recorded video and detect vehicles with the released YOLOX-Tiny model."""

import argparse
import csv
import json
import logging
from collections import Counter
from dataclasses import dataclass
from hashlib import file_digest
from math import isfinite
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from .logging import configure_console_logging

INPUT_SIZE = 416
MODEL_SHA256 = "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"
VEHICLES = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
logger = logging.getLogger("axion.vision")


@dataclass(frozen=True)
class Detection:
    label: str
    confidence: float
    box: tuple[float, float, float, float]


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
    video: Path, model: Path, output: Path, max_frames: int, confidence: float
) -> dict:
    if not video.is_file():
        raise ValueError("Video must be a local file")
    if max_frames < 1 or not 0 < confidence <= 1:
        raise ValueError("Frame limit and confidence are out of range")
    detector = VehicleDetector(model)
    capture = cv2.VideoCapture(str(video), cv2.CAP_FFMPEG)
    counts: Counter[str] = Counter()
    frame_count = 0
    started = perf_counter()
    try:
        if not capture.isOpened():
            raise ValueError("OpenCV could not open the video")
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not isfinite(fps) or fps <= 0:
            raise ValueError("Video frame rate is unavailable")
        output.mkdir(parents=True, exist_ok=False)
        with (output / "detections.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["frame", "time_seconds", "class", "confidence", "x", "y", "width", "height"])
            for frame_index in range(max_frames):
                ok, frame = capture.read()
                if not ok:
                    break
                frame_count += 1
                for detection in detector.detect(frame, confidence):
                    counts[detection.label] += 1
                    writer.writerow([
                        frame_index, frame_index / fps, detection.label,
                        detection.confidence, *detection.box,
                    ])
    finally:
        capture.release()
    if not frame_count:
        raise ValueError("OpenCV did not decode any frames")

    result = {
        "source": "recorded_video",
        "model": "YOLOX-Tiny 0.1.1rc0",
        "model_sha256": MODEL_SHA256,
        "opencv_version": cv2.__version__,
        "frames": frame_count,
        "confidence_threshold": confidence,
        "processing_frames_per_second": frame_count / (perf_counter() - started),
        "detections_per_class": dict(counts),
    }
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
    args = parser.parse_args()
    configure_console_logging()
    try:
        result = inspect_video(args.video, args.model, args.output, args.frames, args.confidence)
    except (OSError, ValueError, cv2.error):
        logger.exception("Video inspection failed", extra={"event": "video_failed"})
        return 1
    logger.info(
        "Processed %s recorded video frames", result["frames"], extra={"event": "video_completed"}
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
