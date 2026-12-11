from __future__ import annotations

import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import urlsplit

import pytest

from aeh.architectures.stateful import StatefulAgent
from aeh.providers import build_provider
from aeh.runner.executor import Executor
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore

TASKS, _ = load_tasks(Path(__file__).parents[1] / "fixtures" / "tasks.json")


@pytest.fixture
def provider_server() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    seen_requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def _respond(self, payload: dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            seen_requests.append(
                {
                    "method": "GET",
                    "path": path,
                    "headers": {key.lower(): value for key, value in self.headers.items()},
                }
            )
            if path == "/health":
                self._respond({}, status=404)
            elif path.endswith("/models") and "/v1beta/" in path:
                self._respond({"models": []})
            elif path.endswith("/models"):
                self._respond({"data": []})
            else:
                self._respond({"error": "not found"}, status=404)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("content-length", "0")))
            path = urlsplit(self.path).path
            seen_requests.append(
                {
                    "method": "POST",
                    "path": path,
                    "headers": {key.lower(): value for key, value in self.headers.items()},
                    "payload": json.loads(body),
                }
            )
            if path.endswith(":generateContent"):
                self._respond(
                    {
                        "candidates": [
                            {
                                "content": {"parts": [{"text": "FINAL: 42"}]},
                                "finishReason": "STOP",
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 12,
                            "candidatesTokenCount": 3,
                        },
                    }
                )
            elif path.endswith("/messages"):
                self._respond(
                    {
                        "content": [{"type": "text", "text": "FINAL: 42"}],
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 12, "output_tokens": 3},
                    }
                )
            else:
                self._respond(
                    {
                        "choices": [
                            {
                                "message": {"content": "FINAL: 42"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
                    }
                )

        def log_message(self, _format: str, *_args: object) -> None:
            _ = (_format, _args)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen_requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize(
    ("name", "model_path", "completion_path", "auth_header", "auth_value"),
    [
        ("openai", "/v1", "/v1/chat/completions", "Authorization", "Bearer integration-token"),
        ("anthropic", "/v1", "/v1/messages", "X-api-key", "integration-token"),
        (
            "gemini",
            "/v1beta",
            "/v1beta/models/integration-test:generateContent",
            "X-goog-api-key",
            "integration-token",
        ),
        (
            "lumina_edge",
            "/v1",
            "/v1/chat/completions",
            "Authorization",
            "Bearer integration-token",
        ),
    ],
)
def test_registered_provider_completes_through_executor(
    provider_server: tuple[str, list[dict[str, Any]]],
    tmp_path: Path,
    name: str,
    model_path: str,
    completion_path: str,
    auth_header: str,
    auth_value: str,
) -> None:
    root, requests = provider_server
    provider = build_provider(
        name,
        "integration-test",
        api_key="integration-token",
        base_url=f"{root}{model_path}",
        retries=0,
    )

    assert provider.health()
    trace = Executor(
        provider,
        trace_store=TraceStore(tmp_path / "results"),
    ).execute(TASKS[0], StatefulAgent(), run_id=f"provider-{name}")

    assert trace.success is True
    assert trace.final_answer == "42"
    assert trace.steps[0].status == "ok"
    completion_request = next(request for request in requests if request["method"] == "POST")
    assert completion_request["path"] == completion_path
    assert completion_request["headers"][auth_header.lower()] == auth_value
