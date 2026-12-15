import asyncio

import pytest

from bot import health_server
from bot.health_server import application_port, handle_health_request
from bot.main import _polling_is_alive


def test_polling_readiness_requires_live_ptb_polling_task():
    class Task:
        def __init__(self, done):
            self._done = done

        def done(self):
            return self._done

    live = type("Updater", (), {"running": True, "_Updater__polling_task": Task(False)})()
    stopped = type("Updater", (), {"running": True, "_Updater__polling_task": Task(True)})()
    missing_task = type("Updater", (), {"running": True})()

    assert _polling_is_alive(live) is True
    assert _polling_is_alive(stopped) is False
    assert _polling_is_alive(missing_task) is False
    assert _polling_is_alive(None) is False


def test_application_port_accepts_paas_port_and_rejects_invalid_values():
    assert application_port("8000") == 8000
    assert application_port("10000") == 10000
    for value in ("", "abc", "999", "65536"):
        with pytest.raises(RuntimeError):
            application_port(value)


def test_health_endpoint_returns_only_generic_status(monkeypatch):
    async def database_ready():
        return True

    monkeypatch.setattr(health_server, "_RUNTIME_READY", True)
    monkeypatch.setattr(health_server, "_database_is_ready", database_ready)

    async def run_request(path: str, method: str = "GET") -> bytes:
        server = await asyncio.start_server(handle_health_request, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(f"{method} {path} HTTP/1.1\r\nHost: test\r\n\r\n".encode("ascii"))
            await writer.drain()
            response = await reader.read()
            writer.close()
            await writer.wait_closed()
            return response
        finally:
            server.close()
            await server.wait_closed()

    health = asyncio.run(run_request("/health"))
    assert health.startswith(b"HTTP/1.1 200 OK\r\n")
    assert health.endswith(b'{"status":"ok"}')
    assert b"BOT_TOKEN" not in health
    assert b"AHANGBAN_API_TOKEN" not in health

    root = asyncio.run(run_request("/"))
    assert root.startswith(b"HTTP/1.1 200 OK\r\n")

    missing = asyncio.run(run_request("/private"))
    assert missing.startswith(b"HTTP/1.1 404 Not Found\r\n")

    head = asyncio.run(run_request("/health", method="HEAD"))
    assert head.startswith(b"HTTP/1.1 200 OK\r\n")
    assert head.endswith(b"\r\n\r\n")


def test_health_is_unavailable_until_polling_and_database_are_ready(monkeypatch):
    monkeypatch.setattr(health_server, "_RUNTIME_READY", False)

    async def database_unavailable():
        return False

    monkeypatch.setattr(health_server, "_database_is_ready", database_unavailable)

    async def request_health() -> bytes:
        server = await asyncio.start_server(handle_health_request, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /health HTTP/1.1\r\nHost: test\r\n\r\n")
            await writer.drain()
            response = await reader.read()
            writer.close()
            await writer.wait_closed()
            return response
        finally:
            server.close()
            await server.wait_closed()

    response = asyncio.run(request_health())
    assert response.startswith(b"HTTP/1.1 503 Service Unavailable\r\n")
    assert response.endswith(b'{"status":"unavailable"}')
    assert b"/home/" not in response
    assert b"AHANGBAN_DB_PATH" not in response
