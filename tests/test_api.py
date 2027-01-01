from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from axion import api, run_service
from axion.api import ServerSettings, create_app
from axion.simulation import ExperimentCancelled


def test_run_stream_reconnect_and_restart_history(tmp_path: Path) -> None:
    settings = ServerSettings(root=tmp_path)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.post("/api/runs", json={
            "controller": "adaptive", "duration_seconds": 120, "demand_scale": 1.5,
        })
        assert response.status_code == 202
        run = response.json()
        assert response.headers["x-request-id"] == run["request_id"]
        resource = f"/api/runs/{run['id']}"
        with client.websocket_connect(f"ws://localhost{resource}/stream") as connection:
            assert connection.receive_json()["id"] == run["id"]
        with client.websocket_connect(f"ws://localhost{resource}/stream") as connection:
            while (completed := connection.receive_json())["status"] == "running":
                pass
        assert completed["status"] == "completed"
        assert completed["result"]["completed_trips"] > 0
        assert completed["result"]["demand_scale"] == 1.5
        assert completed["snapshot"]["time_seconds"] == 120
        assert len(completed["snapshot"]["observations"]) == 4
        assert set(completed["snapshot"]["signals"]) == {"north", "east", "south", "west"}
        assert (tmp_path / run["id"] / "output" / "demand.rou.xml").is_file()
        assert client.get(f"{resource}/decisions").json()[0]["reason"]

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get(resource).json() == completed
        assert client.get("/api/runs").json() == [completed]


def test_busy_run_can_be_cancelled(monkeypatch, tmp_path: Path) -> None:
    running = Event()

    def exercise_cancellation(config, output, *, on_step, cancelled):
        running.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            if cancelled():
                raise ExperimentCancelled
            sleep(0.01)
        raise RuntimeError("Test run was never cancelled")

    monkeypatch.setattr(run_service, "run_experiment", exercise_cancellation)
    with TestClient(create_app(ServerSettings(root=tmp_path)), base_url="http://localhost") as client:
        run = client.post("/api/runs", json={}).json()
        assert running.wait(1)
        assert client.post("/api/runs", json={}).status_code == 503
        resource = f"/api/runs/{run['id']}"
        assert client.post(f"{resource}/cancel").json()["status"] == "cancelling"
        with client.websocket_connect(f"ws://localhost{resource}/stream") as connection:
            while (view := connection.receive_json())["status"] == "cancelling":
                pass
        assert view["status"] == "cancelled"
        assert client.get(f"{resource}/decisions").status_code == 409


def test_shutdown_cancels_and_persists_active_run(monkeypatch, tmp_path: Path) -> None:
    running = Event()

    def wait_for_cancellation(config, output, *, on_step, cancelled):
        running.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            if cancelled():
                raise ExperimentCancelled
            sleep(0.01)
        raise RuntimeError("Test run was never cancelled")

    monkeypatch.setattr(run_service, "run_experiment", wait_for_cancellation)
    monkeypatch.setattr(api, "DRAIN_SECONDS", 1)
    settings = ServerSettings(root=tmp_path)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        run = client.post("/api/runs", json={}).json()
        assert running.wait(1)

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get(f"/api/runs/{run['id']}").json()["status"] == "cancelled"


def test_grid_stream_includes_each_intersection(tmp_path: Path) -> None:
    settings = ServerSettings(root=tmp_path)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.post("/api/runs", json={
            "scenario": "grid", "profile": "surge", "controller": "adaptive", "duration_seconds": 120,
        })
        assert response.status_code == 202
        run_id = response.json()["id"]
        with client.websocket_connect(f"ws://localhost/api/runs/{run_id}/stream") as stream:
            while (finished := stream.receive_json())["status"] == "running":
                pass
        junctions = finished["snapshot"]["junctions"]
        assert finished["status"] == "completed"
        assert finished["result"]["coordinated"]
        assert {junction["junction"] for junction in junctions} == {"nw", "ne", "sw", "se"}
        assert all(len(junction["observations"]) == len(junction["signals"]) == 4 for junction in junctions)
        assert {row["junction"] for row in client.get(f"/api/runs/{run_id}/decisions").json()} == {"nw", "ne", "sw", "se"}


def test_probes_validation_origin_and_metrics(tmp_path: Path) -> None:
    with TestClient(create_app(ServerSettings(root=tmp_path)), base_url="http://localhost") as client:
        assert client.get("/health/startup").json() == {"status": "ok", "probe": "startup"}
        assert client.get("/health/ready").json() == {"status": "ok", "probe": "readiness"}
        assert client.get("/health/live").json() == {"status": "ok", "probe": "liveness"}
        assert client.post("/api/runs", json={"seed": -1}).status_code == 422
        assert client.post("/api/runs", json={"demand_scale": 4}).status_code == 422
        assert client.post("/api/runs", json={"profile": "surge"}).status_code == 422
        assert client.post("/api/runs", json={"scenario": "grid", "profile": "unknown"}).status_code == 422
        assert client.post("/api/runs", json={"scenario": "grid", "no_priority": True}).status_code == 422
        assert client.post("/api/runs", json={"scenario": "grid", "fault": "frozen"}).status_code == 422
        assert client.post("/api/runs", json={"scenario": "grid", "profile": "outage", "fault": "other"}).status_code == 422
        assert client.post("/api/runs", json={}, headers={"Origin": "https://outside.invalid"}).status_code == 403
        assert client.get("/api/scenarios").json()[0]["controllers"] == ["fixed", "actuated", "queue", "adaptive"]
        assert client.get("/api/runs/00000000-0000-0000-0000-000000000000").status_code == 404
        metrics = client.get("/metrics").text
        assert "application_build_info" in metrics
        assert 'route="/api/runs/{run_id}"' in metrics
        assert 'route="/health/live"' not in metrics
        assert 'route="/metrics"' not in metrics
