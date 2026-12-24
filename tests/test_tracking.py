import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cjm_byte_track")

from axion.tracking import ByteTrack, CrossingCounter, TrackLine


@pytest.mark.parametrize("start,end", [((0, 0), (0, 0)), ((0, 0), (1.1, 1)), ((0, 0), (float("nan"), 1))])
def test_line_rejects_invalid_endpoints(start, end) -> None:
    with pytest.raises(ValueError):
        TrackLine(start, end)


def test_crossing_count_is_unique_and_ignores_line_jitter() -> None:
    counter = CrossingCounter((40, 10), (40, 80))
    assert counter.update(7, (30, 50)) is None
    assert counter.update(7, (39, 50)) is None
    assert counter.update(7, (41, 50)) is None
    assert counter.update(7, (50, 50)) == "positive_to_negative"
    assert counter.update(7, (30, 50)) is None
    assert counter.update(7, (50, 50)) is None
    assert counter.counted == {7}


def test_crossing_must_intersect_the_finite_segment() -> None:
    counter = CrossingCounter((40, 10), (40, 80))
    assert counter.update(1, (30, 90)) is None
    assert counter.update(1, (50, 90)) is None
    assert counter.update(1, (50, 50)) is None
    assert counter.update(1, (30, 50)) == "negative_to_positive"


def test_bytetrack_preserves_identity_through_low_scoring_frame() -> None:
    tracker = ByteTrack(fps=30)
    first = np.array([[30, 15, 20, 10, 0.9]])
    weak = np.array([[31, 15, 20, 10, 0.18]])
    frame_shape = (100, 150)
    matches = tracker.update(first, frame_shape)
    assert len(matches) == 1
    assert tracker.update(weak, frame_shape) == matches
    assert tracker.update(np.empty((0, 5)), frame_shape) == []
    assert tracker.update(first, frame_shape) == matches
