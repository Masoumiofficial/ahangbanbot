import asyncio

import pytest

from bot.utils import pinned_https_proxy
from bot.utils.pinned_https_proxy import PinnedHTTPSProxy


@pytest.mark.asyncio
async def test_https_connect_tunnel_uses_the_resolved_public_ip(monkeypatch):
    observed = []

    async def echo_server(reader, writer):
        try:
            while True:
                payload = await reader.read(4096)
                if not payload:
                    break
                writer.write(payload)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    upstream = await asyncio.start_server(echo_server, "127.0.0.1", 0)
    upstream_port = upstream.sockets[0].getsockname()[1]
    original_open_connection = asyncio.open_connection

    async def pinned_open_connection(host, port, **kwargs):
        observed.append((host, port))
        if host == "8.8.8.8":
            return await original_open_connection("127.0.0.1", upstream_port, **kwargs)
        return await original_open_connection(host, port, **kwargs)

    monkeypatch.setattr(pinned_https_proxy, "resolve_public_host", lambda host, port: (host, "8.8.8.8"))
    monkeypatch.setattr(pinned_https_proxy.asyncio, "open_connection", pinned_open_connection)
    proxy = await PinnedHTTPSProxy().start()
    client_writer = None
    try:
        client_reader, client_writer = await original_open_connection("127.0.0.1", int(proxy.url.rsplit(":", 1)[1]))
        client_writer.write(b"CONNECT stream.example.org:443 HTTP/1.1\r\nHost: stream.example.org:443\r\n\r\n")
        await client_writer.drain()
        response = await client_reader.readuntil(b"\r\n\r\n")
        assert response.startswith(b"HTTP/1.1 200 Connection established")

        client_writer.write(b"pinned TLS bytes")
        await client_writer.drain()
        assert await asyncio.wait_for(client_reader.readexactly(len(b"pinned TLS bytes")), timeout=2) == b"pinned TLS bytes"
        assert observed == [("8.8.8.8", 443)]
    finally:
        if client_writer:
            client_writer.close()
            await client_writer.wait_closed()
        await proxy.close()
        upstream.close()
        await upstream.wait_closed()


@pytest.mark.asyncio
async def test_proxy_rejects_non_connect_and_private_dns_destinations(monkeypatch):
    resolved = []

    def reject_private(host, port):
        resolved.append((host, port))
        raise ValueError("private destination")

    monkeypatch.setattr(pinned_https_proxy, "resolve_public_host", reject_private)
    proxy = await PinnedHTTPSProxy().start()
    try:
        port = int(proxy.url.rsplit(":", 1)[1])
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET https://example.org/ HTTP/1.1\r\nHost: example.org\r\n\r\n")
        await writer.drain()
        response = await reader.read()
        writer.close()
        await writer.wait_closed()
        assert response.startswith(b"HTTP/1.1 502 Bad Gateway")
        assert resolved == []

        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"CONNECT private.example.org:443 HTTP/1.1\r\nHost: private.example.org:443\r\n\r\n")
        await writer.drain()
        response = await reader.read()
        writer.close()
        await writer.wait_closed()
        assert response.startswith(b"HTTP/1.1 502 Bad Gateway")
        assert resolved == [("private.example.org", 443)]
    finally:
        await proxy.close()
