from __future__ import annotations

import socket
import threading
import time

from aeh.providers import build_provider


def test_timeout_returns_error_completion_without_raising(monkeypatch) -> None:
    import aeh.providers.retry as retry_mod

    monkeypatch.setattr(retry_mod.time, "sleep", lambda _: None)

    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind(("127.0.0.1", 0))
    server_sock.listen(1)
    port = server_sock.getsockname()[1]

    def handler() -> None:
        conn, _ = server_sock.accept()
        try:
            time.sleep(1.0)  # hold connection open past client timeout
        finally:
            conn.close()
            server_sock.close()

    thread = threading.Thread(target=handler, daemon=True)
    thread.start()
    provider = build_provider(
        "lumina_edge",
        "m",
        base_url=f"http://127.0.0.1:{port}/v1",
        timeout_s=0.1,
        retries=1,
    )
    result = provider.complete(
        [type("M", (), {"role": "user", "content": "hi"})()],
        max_tokens=5,
        temperature=0.0,
        seed=1,
    )
    thread.join(timeout=2)

    assert result.text == ""
    assert result.error in {"TIMEOUT", "CONNECTION_ERROR"}
    assert result.attempts >= 1
    assert result.total_latency_s >= 0.0
    assert result.latency_s == 0.0
    assert result.error_message
