from urllib.parse import urlsplit

import httpx
import pytest

from bot.handlers import song
from bot.utils import network_safety


def test_public_host_resolution_rejects_mixed_public_and_private_answers(monkeypatch):
    def mixed_answers(*_args, **_kwargs):
        return [
            (2, 1, 6, "", ("8.8.8.8", 443)),
            (2, 1, 6, "", ("10.0.0.9", 443)),
        ]

    monkeypatch.setattr(network_safety.socket, "getaddrinfo", mixed_answers)
    with pytest.raises(ValueError, match="private or reserved"):
        network_safety.resolve_public_host("cdn.example.org", 443)


def test_pinned_network_backend_connects_only_to_the_validated_ip():
    class Recorder:
        def __init__(self):
            self.calls = []

        async def connect_tcp(self, host, port, **kwargs):
            self.calls.append((host, port, kwargs))
            return object()

        async def sleep(self, _seconds):
            return None

    async def run():
        backend = song._PinnedNetworkBackend("cdn.example.org", "8.8.8.8")
        recorder = Recorder()
        backend._backend = recorder
        stream = await backend.connect_tcp("cdn.example.org", 443, timeout=2)
        assert stream
        assert recorder.calls[0][0:2] == ("8.8.8.8", 443)
        with pytest.raises(OSError, match="validated media origin"):
            await backend.connect_tcp("10.0.0.8", 443)
        with pytest.raises(OSError, match="validated media origin"):
            await backend.connect_tcp("cdn.example.org", 80)

    import asyncio

    asyncio.run(run())


@pytest.mark.asyncio
async def test_download_revalidates_and_pins_every_redirect_hop(monkeypatch, tmp_path):
    resolved = []
    transport_origins = []
    requests = []

    def fake_resolve(url):
        host = urlsplit(url).hostname
        resolved.append(host)
        return host, "8.8.8.8" if host == "cdn.example.org" else "1.1.1.1"

    async def handler(request):
        requests.append(request.url.host)
        if request.url.host == "cdn.example.org":
            return httpx.Response(
                302,
                headers={"location": "https://media.example.net/audio.mp3"},
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "audio/mpeg"},
            content=b"validated audio",
            request=request,
        )

    def fake_transport(hostname, address):
        transport_origins.append((hostname, address))
        return httpx.MockTransport(handler)

    monkeypatch.setattr(song, "_resolve_public_https_url", fake_resolve)
    monkeypatch.setattr(song, "_PinnedAsyncHTTPTransport", fake_transport)

    path, content_type, filename = await song._download_public_media(
        "https://cdn.example.org/redirect",
        max_bytes=1024,
    )
    try:
        assert resolved == ["cdn.example.org", "media.example.net"]
        assert transport_origins == [
            ("cdn.example.org", "8.8.8.8"),
            ("media.example.net", "1.1.1.1"),
        ]
        assert requests == ["cdn.example.org", "media.example.net"]
        assert content_type == "audio/mpeg"
        assert filename == "audio.mp3"
        assert open(path, "rb").read() == b"validated audio"
    finally:
        __import__("os").unlink(path)


@pytest.mark.asyncio
async def test_download_rejects_redirect_to_private_destination(monkeypatch):
    resolved = []

    def fake_resolve(url):
        host = urlsplit(url).hostname
        resolved.append(host)
        if host == "cdn.example.org":
            return host, "8.8.8.8"
        raise ValueError("private or reserved")

    async def handler(request):
        return httpx.Response(
            302,
            headers={"location": "https://127.0.0.1/internal"},
            request=request,
        )

    monkeypatch.setattr(song, "_resolve_public_https_url", fake_resolve)
    monkeypatch.setattr(song, "_PinnedAsyncHTTPTransport", lambda *_args: httpx.MockTransport(handler))

    with pytest.raises(ValueError, match="Unsafe media URL"):
        await song._download_public_media("https://cdn.example.org/redirect")
    assert resolved == ["cdn.example.org", "127.0.0.1"]
