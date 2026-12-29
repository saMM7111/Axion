from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("opentelemetry.proto")

from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from axion.api import ServerSettings, create_app


def test_otlp_preserves_context_across_the_simulation_thread(tmp_path) -> None:
    exported = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/v1/traces":
                self.send_error(404)
                return
            request = ExportTraceServiceRequest.FromString(
                self.rfile.read(int(self.headers["Content-Length"]))
            )
            for resource in request.resource_spans:
                for scope in resource.scope_spans:
                    exported.extend(scope.spans)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    trace_id = "1234567890abcdef1234567890abcdef"
    parent_id = "0123456789abcdef"
    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as collector:
        worker = Thread(target=collector.serve_forever, daemon=True)
        worker.start()
        try:
            settings = ServerSettings(
                root=tmp_path, trace_endpoint=f"http://127.0.0.1:{collector.server_port}/v1/traces",
            )
            with TestClient(create_app(settings), base_url="http://localhost") as client:
                response = client.post(
                    "/api/runs", json={"duration_seconds": 120},
                    headers={"traceparent": f"00-{trace_id}-{parent_id}-01"},
                )
                assert response.status_code == 202
                run_id = response.json()["id"]
                with client.websocket_connect(f"ws://localhost/api/runs/{run_id}/stream") as stream:
                    while (result := stream.receive_json())["status"] == "running":
                        pass
                assert result["status"] == "completed"
        finally:
            collector.shutdown()
            worker.join()

    spans = {span.name: span for span in exported}
    submit = spans["POST /api/runs"]
    run = spans["simulation.run"]
    assert submit.trace_id == run.trace_id == bytes.fromhex(trace_id)
    assert submit.parent_span_id == bytes.fromhex(parent_id)
    assert run.parent_span_id == submit.span_id
