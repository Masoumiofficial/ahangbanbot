"""Loopback-only HTTPS CONNECT proxy that pins outbound DNS before FFmpeg connects."""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlsplit

from .network_safety import resolve_public_host

log = logging.getLogger("ahangban.pinned_https_proxy")

_MAX_REQUEST_LINE = 4096
_MAX_HEADER_BYTES = 16 * 1024
_MAX_HEADER_COUNT = 32
_CONNECT_TIMEOUT = 8.0


class PinnedHTTPSProxy:
    """Permit HTTPS CONNECT only, resolving and pinning each public destination independently."""

    def __init__(self, max_connections: int = 8):
        self._server: asyncio.AbstractServer | None = None
        self._connections = asyncio.Semaphore(max(1, min(32, int(max_connections))))
        self._client_tasks: set[asyncio.Task] = set()

    @property
    def url(self) -> str:
        if not self._server or not self._server.sockets:
            raise RuntimeError("pinned HTTPS proxy is not running")
        port = int(self._server.sockets[0].getsockname()[1])
        return f"http://127.0.0.1:{port}"

    async def start(self) -> "PinnedHTTPSProxy":
        if self._server:
            return self
        self._server = await asyncio.start_server(
            self._handle_client,
            host="127.0.0.1",
            port=0,
            limit=_MAX_HEADER_BYTES,
        )
        return self

    async def close(self) -> None:
        server, self._server = self._server, None
        if server:
            server.close()
            await server.wait_closed()
        current = asyncio.current_task()
        clients = [task for task in self._client_tasks if task is not current and not task.done()]
        if clients:
            _done, pending = await asyncio.wait(clients, timeout=2.0)
            for task in pending:
                task.cancel()
            await asyncio.gather(*clients, return_exceptions=True)

    async def _write_error(self, writer: asyncio.StreamWriter, status: str) -> None:
        try:
            writer.write(
                f"HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n".encode("ascii")
            )
            await writer.drain()
        except (ConnectionError, OSError):
            pass

    @staticmethod
    def _parse_authority(authority: str) -> tuple[str, int]:
        if not authority or "@" in authority:
            raise ValueError("invalid CONNECT authority")
        parsed = urlsplit("//" + authority)
        if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("invalid CONNECT authority")
        if not parsed.hostname or parsed.port != 443:
            raise ValueError("only public HTTPS port 443 is allowed")
        return parsed.hostname, int(parsed.port)

    async def _read_connect_request(self, reader: asyncio.StreamReader) -> tuple[str, int]:
        request_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
        if not request_line or len(request_line) > _MAX_REQUEST_LINE or not request_line.endswith(b"\n"):
            raise ValueError("invalid proxy request line")
        try:
            method, authority, version = request_line.decode("ascii").strip().split()
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("invalid proxy request line") from exc
        if method.upper() != "CONNECT" or version not in ("HTTP/1.0", "HTTP/1.1"):
            raise ValueError("only HTTPS CONNECT is allowed")

        header_bytes = 0
        for _ in range(_MAX_HEADER_COUNT):
            header = await asyncio.wait_for(reader.readline(), timeout=5.0)
            header_bytes += len(header)
            if not header or header_bytes > _MAX_HEADER_BYTES:
                raise ValueError("proxy headers are too large")
            if header in (b"\r\n", b"\n"):
                break
            if b":" not in header:
                raise ValueError("invalid proxy header")
        else:
            raise ValueError("too many proxy headers")

        return self._parse_authority(authority)

    @staticmethod
    async def _pipe(source: asyncio.StreamReader, destination: asyncio.StreamWriter) -> None:
        while True:
            chunk = await source.read(64 * 1024)
            if not chunk:
                break
            destination.write(chunk)
            await destination.drain()
        try:
            destination.write_eof()
            await destination.drain()
        except (AttributeError, ConnectionError, OSError, RuntimeError):
            pass

    async def _relay(self, client_reader, client_writer, remote_reader, remote_writer) -> None:
        tasks = {
            asyncio.create_task(self._pipe(client_reader, remote_writer)),
            asyncio.create_task(self._pipe(remote_reader, client_writer)),
        }
        try:
            _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task:
            self._client_tasks.add(task)
        remote_writer = None
        tunnel_ready = False
        try:
            hostname, port = await self._read_connect_request(reader)
            async with self._connections:
                normalized_host, address = await asyncio.to_thread(resolve_public_host, hostname, port)
                remote_reader, remote_writer = await asyncio.wait_for(
                    asyncio.open_connection(address, port, limit=_MAX_HEADER_BYTES),
                    timeout=_CONNECT_TIMEOUT,
                )
                writer.write(b"HTTP/1.1 200 Connection established\r\nConnection: close\r\n\r\n")
                await writer.drain()
                tunnel_ready = True
                await self._relay(reader, writer, remote_reader, remote_writer)
        except asyncio.CancelledError:
            raise
        except (ValueError, OSError, asyncio.TimeoutError) as exc:
            log.info("Pinned HTTPS proxy rejected or could not connect (%s).", type(exc).__name__)
            if not tunnel_ready:
                await self._write_error(writer, "502 Bad Gateway")
        except Exception as exc:
            log.warning("Pinned HTTPS proxy failed (%s).", type(exc).__name__)
            if not tunnel_ready:
                await self._write_error(writer, "502 Bad Gateway")
        finally:
            if remote_writer:
                remote_writer.close()
                try:
                    await remote_writer.wait_closed()
                except (ConnectionError, OSError, RuntimeError):
                    pass
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError, RuntimeError):
                pass
            if task:
                self._client_tasks.discard(task)
