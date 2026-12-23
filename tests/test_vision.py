from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cv2")

from axion.vision import GRID, VehicleDetector, decode_detections


def test_decode_filters_and_deduplicates_car_detections() -> None:
    output = np.zeros((1, len(GRID), 85), dtype=np.float32)
    output[0, 0, :5] = [4, 4, 0, 0, 0.9]
    output[0, 0, 7] = 0.9
    output[0, 1, :5] = [3, 4, 0, 0, 0.8]
    output[0, 1, 7] = 0.9
    output[0, 2, :5] = [8, 8, 0, 0, 1]
    output[0, 2, 5] = 1

    detections = decode_detections(output, width=416, height=416, scale=1, confidence=0.25)
    assert len(detections) == 1
    assert detections[0].label == "car"
    assert detections[0].confidence == pytest.approx(0.81)
    assert detections[0].box == (28, 28, 8, 8)
    assert decode_detections(output, width=416, height=416, scale=1, confidence=0.9) == []


def test_model_fingerprint_rejects_unexpected_graph(tmp_path: Path) -> None:
    model = tmp_path / "example.onnx"
    model.write_bytes(b"not the released graph")
    with pytest.raises(ValueError, match="Model hash"):
        VehicleDetector(model)
