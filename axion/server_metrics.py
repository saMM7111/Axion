"""Metrics for the local Axion HTTP service."""

from prometheus_client import (
    CollectorRegistry, Counter, GCCollector, Gauge, Histogram, PlatformCollector, ProcessCollector,
)

HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10)


class ServerMetrics:
    def __init__(self, version: str, commit: str) -> None:
        self.registry = registry = CollectorRegistry()
        ProcessCollector(registry=registry)
        PlatformCollector(registry=registry)
        GCCollector(registry=registry)
        Gauge("application_build_info", "Axion build identity", ["version", "commit"],
              registry=registry).labels(version, commit).set(1)
        self.requests = Counter(
            "http_server_requests_total", "HTTP requests", ["method", "route", "status_code"],
            registry=registry,
        )
        self.request_duration = Histogram(
            "http_server_request_duration_seconds", "HTTP request duration",
            ["method", "route", "status_code"], buckets=HTTP_BUCKETS, registry=registry,
        )
        self.in_flight = Gauge("http_server_requests_in_flight", "Concurrent HTTP requests", registry=registry)
        self.operations = Counter("application_operations_total", "Run operations",
                                  ["operation", "outcome"], registry=registry)
        self.operation_duration = Histogram("application_operation_duration_seconds", "Run duration",
                                            ["operation", "outcome"], registry=registry)
        self.operation_in_flight = Gauge("application_operations_in_flight", "Active run operations",
                                         ["operation"], registry=registry)
        self.dependencies = Counter("application_dependency_requests_total", "Simulator invocations",
                                    ["dependency", "operation", "outcome"], registry=registry)
        self.dependency_duration = Histogram(
            "application_dependency_request_duration_seconds", "Simulator invocation duration",
            ["dependency", "operation", "outcome"], registry=registry,
        )
        self.websockets = Counter("axion_websocket_sessions_total", "WebSocket sessions by event",
                                  ["event"], registry=registry)
        self.websockets_active = Gauge("axion_websocket_sessions_active", "Open WebSocket sessions",
                                       registry=registry)
        self.websocket_duration = Histogram("axion_websocket_session_duration_seconds",
                                            "WebSocket session duration", registry=registry)
        self.draining = Gauge("axion_draining", "Service is draining", registry=registry)
