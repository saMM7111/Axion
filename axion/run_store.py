"""PostgreSQL persistence for local simulation history and evidence."""

import csv
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter

import psycopg
from opentelemetry.trace import SpanKind, StatusCode, Tracer, get_tracer
from psycopg.types.json import Jsonb

from .grid import GRID_OFFSETS
from .server_metrics import ServerMetrics


@dataclass(frozen=True)
class RunState:
    id: str
    experiment: dict
    status: str
    created_at: str
    request_id: str
    finished_at: str | None = None
    failure_reason: str | None = None
    result: dict | None = None
    snapshot: dict | None = None


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    name: str
    user: str
    password: str = field(repr=False)
    port: int = 5432

    @classmethod
    def from_environment(cls) -> "DatabaseSettings | None":
        keys = ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD")
        if not any(key in os.environ for key in (*keys, "DB_PORT")):
            return None
        values = [os.environ.get(key, "") for key in keys]
        missing = [key for key, value in zip(keys, values, strict=True) if not value.strip()]
        if missing:
            raise ValueError(f"Missing PostgreSQL settings {', '.join(missing)}")
        port = int(os.environ.get("DB_PORT", "5432"))
        if not 1 <= port <= 65535:
            raise ValueError("DB_PORT must be between 1 and 65535")
        return cls(*values, port)


class StorageUnavailable(OSError):
    """The configured database could not complete a storage operation."""


class PostgresRunStore:
    def __init__(self, config: DatabaseSettings, metrics: ServerMetrics, tracer: Tracer | None = None) -> None:
        self.config = config
        self.metrics = metrics
        self.tracer = tracer or get_tracer("axion")

    @contextmanager
    def connection(self, operation: str):
        started = perf_counter()
        outcome = "error"
        config = self.config
        with self.tracer.start_as_current_span(
            f"postgres.{operation}", kind=SpanKind.CLIENT, attributes={"db.system.name": "postgresql"},
            record_exception=False, set_status_on_exception=False,
        ) as span:
            try:
                with psycopg.connect(
                    host=config.host, port=config.port, dbname=config.name, user=config.user,
                    password=config.password, connect_timeout=2,
                    options="-c statement_timeout=2000 -c timezone=UTC",
                ) as connection:
                    yield connection
                outcome = "success"
            except psycopg.Error as error:
                span.set_status(StatusCode.ERROR)
                raise StorageUnavailable("PostgreSQL operation failed") from error
            finally:
                span.set_attribute("axion.outcome", outcome)
                self.metrics.dependencies.labels("postgres", operation, outcome).inc()
                self.metrics.dependency_duration.labels("postgres", operation, outcome).observe(
                    perf_counter() - started
                )

    def ready(self) -> bool:
        try:
            with self.connection("readiness") as connection:
                required = ["junction", *GRID_OFFSETS]
                count = connection.execute(
                    "SELECT count(*) FROM axion_junctions WHERE id = ANY(%s)", (required,),
                ).fetchone()
                return count == (len(required),)
        except StorageUnavailable:
            return False

    def load(self) -> list[RunState]:
        with self.connection("load_history") as connection:
            rows = connection.execute(
                """SELECT r.id, r.experiment, r.status, r.created_at, r.request_id,
                          r.finished_at, r.failure_reason, result.summary, r.snapshot
                   FROM axion_runs r LEFT JOIN axion_results result ON result.run_id = r.id"""
            ).fetchall()
        return [
            RunState(str(run_id), experiment, status, created.isoformat(), request_id,
                     finished.isoformat() if finished else None, reason, result, snapshot)
            for run_id, experiment, status, created, request_id, finished, reason, result, snapshot in rows
        ]

    def save(self, run: RunState, artifacts: Path) -> None:
        with self.connection("save_run") as connection:
            connection.execute(
                """INSERT INTO axion_runs
                       (id, experiment, status, created_at, request_id, finished_at, failure_reason, snapshot)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status,
                       finished_at = EXCLUDED.finished_at, failure_reason = EXCLUDED.failure_reason,
                       snapshot = EXCLUDED.snapshot""",
                (
                    run.id, Jsonb(run.experiment), run.status, run.created_at, run.request_id,
                    run.finished_at, run.failure_reason, Jsonb(run.snapshot) if run.snapshot else None,
                ),
            )
            if run.status == "completed" and run.result is not None:
                self._save_evidence(connection, run.id, artifacts)
                connection.execute(
                    """INSERT INTO axion_results (run_id, summary) VALUES (%s, %s)
                       ON CONFLICT (run_id) DO UPDATE SET summary = EXCLUDED.summary""",
                    (run.id, Jsonb(run.result)),
                )
            if run.status == "failed" and run.failure_reason:
                connection.execute(
                    """INSERT INTO axion_incidents (run_id, sequence, kind, occurred_at)
                       VALUES (%s, 1, %s, %s) ON CONFLICT DO NOTHING""",
                    (run.id, run.failure_reason, run.finished_at),
                )

    def _save_evidence(self, connection: psycopg.Connection, run_id: str, artifacts: Path) -> None:
        with (
            connection.cursor() as cursor,
            (artifacts / "traffic.csv").open(encoding="utf-8", newline="") as traffic,
            (artifacts / "decisions.csv").open(encoding="utf-8", newline="") as decisions,
        ):
            cursor.executemany(
                """INSERT INTO axion_observations
                       (run_id, time_seconds, junction_id, approach, vehicles, queued, wait_seconds,
                        signal_state, arrivals, source, age_seconds, quality)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (
                    (run_id, row["time_seconds"], row["junction"], row["approach"], row["vehicles"],
                     row["queued"], row["lane_wait_seconds"], row["signal_state"],
                     row["arrivals_last_15_seconds"], row["source"], row["age_seconds"], row["quality"])
                    for row in csv.DictReader(traffic)
                ),
            )
            cursor.executemany(
                """INSERT INTO axion_decisions
                       (run_id, sequence, time_seconds, junction_id, controller, phase, signal_state,
                        expected_duration_seconds, reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (
                    (run_id, sequence, row["time_seconds"], row["junction"], row["controller"],
                     row["phase"], row["signal_state"], row["expected_duration_seconds"], row["reason"])
                    for sequence, row in enumerate(csv.DictReader(decisions))
                ),
            )

    def decisions(self, run_id: str) -> list[dict]:
        with self.connection("read_decisions") as connection:
            rows = connection.execute(
                """SELECT time_seconds::text, junction_id, controller, phase, signal_state,
                          expected_duration_seconds::text, reason
                   FROM axion_decisions WHERE run_id = %s ORDER BY sequence""", (run_id,)
            ).fetchall()
        names = ("time_seconds", "junction", "controller", "phase", "signal_state",
                 "expected_duration_seconds", "reason")
        return [dict(zip(names, row, strict=True)) for row in rows]
