"""One cancellable SUMO run at a time with durable local history."""

import csv
import json
import logging
from contextvars import copy_context
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock, Thread
from tempfile import TemporaryFile
from time import perf_counter
from uuid import UUID, uuid4

from opentelemetry.trace import StatusCode, Tracer, get_current_span

from .server_metrics import ServerMetrics
from .simulation import Experiment, ExperimentCancelled, StepSnapshot, run_experiment
from .run_store import PostgresRunStore, RunState, StorageUnavailable

logger = logging.getLogger(__name__)
ACTIVE_STATES = {"running", "cancelling"}


class RunUnavailable(Exception):
    """The worker is busy or draining."""


class RunService:
    def __init__(
        self, root: Path, metrics: ServerMetrics, tracer: Tracer, store: PostgresRunStore | None = None,
    ) -> None:
        self.root = root
        self.metrics = metrics
        self.store = store
        self.tracer = tracer
        self.lock = Lock()
        self.started = False
        self.accepting = False
        self.runs: dict[str, RunState] = {}
        self.latest: StepSnapshot | None = None
        self.active: tuple[str, Event, Thread] | None = None

    def start(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with TemporaryFile(dir=self.root):
            pass
        if self.store is not None and not self.store.ready():
            raise StorageUnavailable("PostgreSQL unavailable or Axion migrations incomplete")
        runs = self.store.load() if self.store is not None else self._read_local_history()
        for run in runs:
            if run.status in ACTIVE_STATES:
                result = self.root / run.id / "output" / "run.json"
                recovered = json.loads(result.read_text(encoding="utf-8")) if result.is_file() else None
                run = replace(
                    run, status="completed" if recovered is not None else "failed",
                    finished_at=datetime.now(UTC).isoformat(), result=recovered,
                    failure_reason=None if recovered is not None else "service_restarted",
                )
                self._save(run)
            self.runs[run.id] = run
        self.accepting = True
        self.started = True

    def _read_local_history(self) -> list[RunState]:
        runs = []
        for file in self.root.glob("*/state.json"):
            try:
                run_id = str(UUID(file.parent.name))
            except ValueError:
                continue
            run = RunState(**json.loads(file.read_text(encoding="utf-8")))
            if run.id != run_id:
                raise ValueError("Run history ID does not match its directory")
            runs.append(run)
        return runs

    def _save(self, run: RunState) -> None:
        if self.store is not None:
            self.store.save(run, self.root / run.id / "output")
            return
        path = self.root / run.id / "state.json"
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(asdict(run)) + "\n", encoding="utf-8")
        pending.replace(path)

    def submit(self, experiment: Experiment, request_id: str) -> dict:
        with self.lock:
            if not self.accepting or self.active is not None:
                self.metrics.operations.labels("run_simulation", "rejected").inc()
                raise RunUnavailable
            run_id = str(uuid4())
            (self.root / run_id).mkdir()
            run = RunState(run_id, asdict(experiment), "running", datetime.now(UTC).isoformat(), request_id)
            self._save(run)
            self.runs[run_id] = run
            stop = Event()
            worker = Thread(target=copy_context().run, args=(self._execute, run, experiment, stop), daemon=True)
            self.active = run_id, stop, worker
            self.latest = None
            worker.start()
            return self._view(run)

    def _publish(self, snapshot: StepSnapshot) -> None:
        with self.lock:
            self.latest = snapshot

    def _execute(self, run: RunState, experiment: Experiment, stop: Event) -> None:
        with self.tracer.start_as_current_span(
            "simulation.run", attributes={"axion.controller": experiment.controller},
            record_exception=False, set_status_on_exception=False,
        ):
            self._run(run, experiment, stop)

    def _run(self, run: RunState, experiment: Experiment, stop: Event) -> None:
        start = perf_counter()
        active = self.metrics.operation_in_flight.labels("run_simulation")
        active.inc()
        result = reason = None
        try:
            result = run_experiment(
                experiment, self.root / run.id / "output",
                on_step=self._publish, cancelled=stop.is_set,
            )
            status, outcome = "completed", "success"
        except ExperimentCancelled:
            status = outcome = "cancelled"
        except Exception:
            status, outcome, reason = "failed", "error", "simulation_failed"
            logger.exception("Simulation failed", extra={"event": "simulation_failed", "requestId": run.request_id})
        finally:
            active.dec()
        elapsed = perf_counter() - start
        self.metrics.dependencies.labels("sumo", "run", outcome).inc()
        self.metrics.dependency_duration.labels("sumo", "run", outcome).observe(elapsed)
        with self.lock:
            finished = replace(run, status=status, finished_at=datetime.now(UTC).isoformat(),
                               failure_reason=reason, result=result,
                               snapshot=asdict(self.latest) if self.latest else None)
            try:
                self._save(finished)
            except OSError:
                logger.exception("Could not save run status", extra={"event": "run_storage_failed"})
                finished = replace(finished, status="failed", failure_reason="storage_failed")
                outcome = "error"
            self.runs[run.id] = finished
            self.active = None
        self.metrics.operations.labels("run_simulation", outcome).inc()
        self.metrics.operation_duration.labels("run_simulation", outcome).observe(elapsed)
        span = get_current_span()
        span.set_attribute("axion.outcome", outcome)
        if outcome == "error":
            span.set_status(StatusCode.ERROR)
        logger.info("Simulation run %s", finished.status, extra={
            "event": "simulation_finished", "requestId": run.request_id, "operation": "run_simulation",
        })

    def _view(self, run: RunState) -> dict:
        view = asdict(run)
        is_current = self.active is not None and run.id == self.active[0]
        if is_current and self.latest is not None:
            view["snapshot"] = asdict(self.latest)
        return view

    def get(self, run_id: UUID) -> dict:
        with self.lock:
            return self._view(self.runs[str(run_id)])

    def history(self) -> list[dict]:
        with self.lock:
            ordered = sorted(self.runs.values(), key=lambda run: run.created_at, reverse=True)
            return [self._view(run) for run in ordered[:50]]

    def cancel(self, run_id: UUID) -> dict:
        with self.lock:
            run = self.runs[str(run_id)]
            if run.status == "running" and self.active is not None and self.active[0] == run.id:
                run = replace(run, status="cancelling")
                self._save(run)
                self.runs[run.id] = run
                self.active[1].set()
            return self._view(run)

    def decisions(self, run_id: UUID) -> list[dict]:
        run = self.get(run_id)
        if run["status"] != "completed":
            raise RunUnavailable
        if self.store is not None:
            return self.store.decisions(str(run_id))
        with (self.root / str(run_id) / "output" / "decisions.csv").open(encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def shutdown(self, timeout: float) -> bool:
        deadline = perf_counter() + timeout
        self.accepting = False
        self.metrics.draining.set(1)
        if not self.lock.acquire(timeout=timeout):
            return False
        try:
            if self.active is None:
                return True
            _, stop, worker = self.active
        finally:
            self.lock.release()
        worker.join(min(2, timeout / 4, max(0, deadline - perf_counter())))
        if worker.is_alive():
            stop.set()
            worker.join(max(0, deadline - perf_counter()))
        return not worker.is_alive()
