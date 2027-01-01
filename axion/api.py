"""Serve the local Axion simulation API."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from tomllib import load
from typing import Literal
from uuid import UUID, uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .grid import GRID_OFFSETS, GRID_PROFILES
from .logging import configure_console_logging
from .run_service import ACTIVE_STATES, RunService, RunUnavailable
from .run_store import DatabaseSettings, PostgresRunStore, StorageUnavailable
from .sensors import SENSOR_FAULTS
from .server_metrics import ServerMetrics
from .server_tracing import TraceLogFilter, create_tracer_provider, shutdown_traces
from .simulation import CONTROLLERS, DURATION_SECONDS, Experiment

logger = logging.getLogger(__name__)
PROBE_PATHS = {"/metrics", "/health/startup", "/health/ready", "/health/live"}
HTTP_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
LOCAL_HOSTS = ["localhost", "127.0.0.1"]
DRAIN_SECONDS = 12
traceparent = TraceContextTextMapPropagator()


@dataclass(frozen=True)
class ServerSettings:
    root: Path = Path("results/api")
    host: str = "127.0.0.1"
    port: int = 8000
    database: DatabaseSettings | None = None
    trace_endpoint: str | None = None

    @classmethod
    def from_environment(cls) -> "ServerSettings":
        settings = cls(
            Path(os.environ.get("AXION_RUN_DIR", "results/api")),
            os.environ.get("APP_HOST", "127.0.0.1"),
            int(os.environ.get("APP_PORT", "8000")),
            DatabaseSettings.from_environment(),
            os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"),
        )
        if settings.host not in (*LOCAL_HOSTS, "0.0.0.0"):
            raise ValueError("APP_HOST must be localhost, 127.0.0.1 or 0.0.0.0")
        if not 1 <= settings.port <= 65535:
            raise ValueError("APP_PORT must be between 1 and 65535")
        return settings


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scenario: Literal["four_way", "grid"] = "four_way"
    controller: str = Field(default="fixed", max_length=16)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    duration_seconds: int = Field(default=DURATION_SECONDS, ge=1, le=DURATION_SECONDS)
    demand_scale: float = Field(default=1.0, ge=0.25, le=3)
    profile: str = Field(default="balanced", max_length=24)
    independent: bool = False
    no_priority: bool = False
    fault: str = Field(default="missing", max_length=16)
    no_fallback: bool = False

    @field_validator("controller")
    @classmethod
    def supported_controller(cls, value: str) -> str:
        if value not in CONTROLLERS:
            raise ValueError("Unknown simulation controller")
        return value


def create_app(settings: ServerSettings | None = None) -> FastAPI:
    settings = settings or ServerSettings.from_environment()
    project_root = Path(__file__).resolve().parents[1]
    with (project_root / "pyproject.toml").open("rb") as file:
        version = load(file)["project"]["version"]
    metrics = ServerMetrics(version, os.environ.get("APP_COMMIT", "local"))
    provider = create_tracer_provider(version, settings.trace_endpoint)
    tracer = provider.get_tracer("axion")
    store = PostgresRunStore(settings.database, metrics, tracer) if settings.database is not None else None
    service = RunService(settings.root, metrics, tracer, store)
    database_available = True

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            service.start()
            logger.info("Simulation API ready", extra={"event": "startup_completed"})
            yield
        finally:
            if service.started:
                logger.info("Simulation API draining", extra={"event": "shutdown_started"})
                stopped = await asyncio.to_thread(service.shutdown, DRAIN_SECONDS)
                if not stopped:
                    logger.error("Simulation exceeded the drain timeout", extra={"event": "shutdown_timeout"})
            if not await asyncio.to_thread(shutdown_traces, provider):
                logger.warning("Trace export exceeded the flush timeout", extra={"event": "trace_shutdown_timeout"})
            if service.started:
                logger.info("Simulation API stopped", extra={"event": "shutdown_completed"})

    app = FastAPI(title="Axion", version=version, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    @app.middleware("http")
    async def observe_http(request: Request, call_next):
        if request.url.path in PROBE_PATHS:
            return await call_next(request)
        started = perf_counter()
        request_id = uuid4().hex
        request.state.request_id = request_id
        status = 500
        method = request.method if request.method in HTTP_METHODS else "OTHER"
        metrics.in_flight.inc()
        with tracer.start_as_current_span(
            method, context=traceparent.extract(request.headers), kind=SpanKind.SERVER,
            record_exception=False, set_status_on_exception=False,
        ) as span:
            try:
                origin = request.headers.get("origin")
                if method not in {"GET", "HEAD", "OPTIONS"} and origin and origin != str(request.base_url).rstrip("/"):
                    response = JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
                else:
                    response = await call_next(request)
                status = response.status_code
                response.headers["X-Request-ID"] = request_id
                return response
            finally:
                metrics.in_flight.dec()
                route = getattr(request.scope.get("route"), "path", "unmatched")
                elapsed = perf_counter() - started
                metrics.requests.labels(method, route, status).inc()
                metrics.request_duration.labels(method, route, status).observe(elapsed)
                span.update_name(f"{method} {route}")
                span.set_attributes({
                    "http.request.method": method, "http.route": route,
                    "http.response.status_code": status,
                })
                if status >= 500:
                    span.set_status(StatusCode.ERROR)
                logger.info("HTTP request finished", extra={
                    "event": "http_access", "requestId": request_id, "method": method,
                    "url": route, "responseStatus": status, "responseTime": round(elapsed * 1000, 2),
                })

    @app.get("/health/startup")
    async def startup():
        return JSONResponse(
            {"status": "ok" if service.started else "starting", "probe": "startup"},
            status_code=200 if service.started else 503,
        )

    @app.get("/health/ready")
    async def ready():
        nonlocal database_available
        available = service.accepting
        response = {"probe": "readiness"}
        if available and store is not None:
            available = await asyncio.to_thread(store.ready)
            response["checks"] = {"database": "ok" if available else "unavailable"}
            if available != database_available:
                database_available = available
                level = logging.INFO if available else logging.WARNING
                logger.log(level, "PostgreSQL readiness changed", extra={"event": "database_readiness_changed"})
        response["status"] = "ok" if available else "not_ready"
        return JSONResponse(response, status_code=200 if available else 503)

    @app.get("/health/live")
    async def live():
        return {"status": "ok", "probe": "liveness"}

    @app.get("/metrics", include_in_schema=False)
    async def scrape():
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/scenarios")
    async def scenarios():
        return [
            {"id": "four_way", "junctions": ["junction"], "controllers": CONTROLLERS, "profiles": ["balanced"]},
            {"id": "grid", "junctions": list(GRID_OFFSETS), "controllers": CONTROLLERS, "profiles": GRID_PROFILES,
             "sensor_faults": SENSOR_FAULTS},
        ]

    @app.post("/api/runs", status_code=202)
    def submit(body: RunRequest, request: Request):
        try:
            experiment = Experiment(**body.model_dump())
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        try:
            return service.submit(experiment, request.state.request_id)
        except RunUnavailable:
            raise HTTPException(503, "Simulation worker is busy or draining") from None
        except StorageUnavailable:
            raise HTTPException(503, "Run storage is unavailable") from None

    @app.get("/api/runs")
    def history():
        return service.history()

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: UUID):
        try:
            return service.get(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found") from None

    @app.post("/api/runs/{run_id}/cancel")
    def cancel(run_id: UUID):
        try:
            return service.cancel(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found") from None
        except StorageUnavailable:
            raise HTTPException(503, "Run storage is unavailable") from None

    @app.get("/api/runs/{run_id}/decisions")
    def decisions(run_id: UUID):
        try:
            return service.decisions(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found") from None
        except RunUnavailable:
            raise HTTPException(409, "Decisions are available after completion") from None
        except StorageUnavailable:
            raise HTTPException(503, "Run storage is unavailable") from None

    async def dispatch_stream(websocket: WebSocket, run_id: UUID):
        metrics.websockets.labels("attempt").inc()
        origin = websocket.headers.get("origin")
        scheme = "https" if websocket.url.scheme == "wss" else "http"
        if origin and origin != f"{scheme}://{websocket.url.netloc}":
            metrics.websockets.labels("rejected").inc()
            await websocket.close(code=1008)
            return
        try:
            view = service.get(run_id)
        except KeyError:
            metrics.websockets.labels("rejected").inc()
            await websocket.close(code=1008)
            return
        await websocket.accept()
        logger.info("Opened simulation stream", extra={
            "event": "websocket_opened", "requestId": view["request_id"],
        })
        metrics.websockets.labels("established").inc()
        metrics.websockets_active.inc()
        started = perf_counter()
        try:
            previous = None
            while service.accepting:
                if view != previous:
                    await websocket.send_json(view)
                if view["status"] not in ACTIVE_STATES:
                    await websocket.close()
                    return
                previous = view
                try:
                    message = await asyncio.wait_for(websocket.receive(), timeout=0.1)
                    if message["type"] == "websocket.disconnect":
                        if message.get("code") not in (1000, 1001):
                            metrics.websockets.labels("abnormal_close").inc()
                        return
                except TimeoutError:
                    pass
                view = service.get(run_id)
            await websocket.close(code=1012)
        except WebSocketDisconnect as error:
            if error.code not in (1000, 1001, 1012):
                metrics.websockets.labels("abnormal_close").inc()
        finally:
            metrics.websockets_active.dec()
            metrics.websocket_duration.observe(perf_counter() - started)
            logger.info("Closed simulation stream", extra={
                "event": "websocket_closed", "requestId": view["request_id"],
            })

    @app.websocket("/api/runs/{run_id}/stream")
    async def stream(websocket: WebSocket, run_id: UUID):
        route = "/api/runs/{run_id}/stream"
        with tracer.start_as_current_span(
            f"WS {route}", context=traceparent.extract(websocket.headers), kind=SpanKind.SERVER,
            attributes={"http.route": route}, record_exception=False, set_status_on_exception=False,
        ):
            await dispatch_stream(websocket, run_id)

    dashboard = project_root / "dashboard" / "dist"
    if (dashboard / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dashboard, html=True), name="dashboard")
    return app


def main() -> int:
    configure_console_logging(TraceLogFilter())
    try:
        settings = ServerSettings.from_environment()
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_config=None,
                    access_log=False, proxy_headers=False, timeout_graceful_shutdown=DRAIN_SECONDS)
    except (OSError, ValueError):
        logger.exception("Simulation API failed", extra={"event": "api_failed"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
