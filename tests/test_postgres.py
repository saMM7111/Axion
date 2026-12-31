import os
from pathlib import Path

import pytest

pytest.importorskip("psycopg")

from fastapi.testclient import TestClient

from axion.api import ServerSettings, create_app
from axion.run_store import DatabaseSettings, PostgresRunStore
from axion.server_metrics import ServerMetrics


def test_database_config_requires_complete_credentials(monkeypatch) -> None:
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    assert DatabaseSettings.from_environment() is None
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    with pytest.raises(ValueError, match="Missing PostgreSQL settings DB_NAME, DB_USER, DB_PASSWORD"):
        DatabaseSettings.from_environment()


@pytest.mark.skipif(os.environ.get("AXION_TEST_POSTGRES") != "1", reason="Requires a migrated database")
@pytest.mark.parametrize(("scenario", "lane_count"), [("four_way", 4), ("grid", 16)])
def test_api_persists_run_results_and_decisions_in_postgres(tmp_path: Path, scenario: str, lane_count: int) -> None:
    database = DatabaseSettings.from_environment()
    assert database is not None
    settings = ServerSettings(root=tmp_path / "first", database=database)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/health/ready").json()["checks"] == {"database": "ok"}
        response = client.post("/api/runs", json={"scenario": scenario, "controller": "adaptive", "duration_seconds": 120})
        assert response.status_code == 202
        run_id = response.json()["id"]
        resource = f"/api/runs/{run_id}"
        with client.websocket_connect(f"ws://localhost{resource}/stream") as stream:
            while (finished := stream.receive_json())["status"] == "running":
                pass
        assert finished["status"] == "completed"
        decisions = client.get(resource + "/decisions").json()
        assert decisions and decisions[0]["reason"]
        assert finished["result"]["completed_trips"] > 0

    recovered = ServerSettings(root=tmp_path / "fresh", database=database)
    with TestClient(create_app(recovered), base_url="http://localhost") as client:
        assert client.get(resource).json() == finished
        assert client.get(resource + "/decisions").json() == decisions

    store = PostgresRunStore(database, ServerMetrics("test", "local"))
    with store.connection("verify_test_run") as connection:
        count = connection.execute(
            "SELECT count(*) FROM axion_observations WHERE run_id = %s", (run_id,)
        ).fetchone()
        assert count == (120 * lane_count,)
        assert connection.execute(
            "SELECT has_schema_privilege(current_user, 'public', 'CREATE')"
        ).fetchone() == (False,)
