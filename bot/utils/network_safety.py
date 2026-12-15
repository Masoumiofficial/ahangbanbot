"""Shared URL/DNS checks for outbound requests made on behalf of users or bot settings."""

from __future__ import annotations

import ipaddress
import socket


_LOCAL_HOSTS = {"localhost", "localhost.localdomain"}
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".test", ".invalid")


def resolve_public_host(hostname: str, port: int = 443) -> tuple[str, str]:
    """Return an IDNA hostname and one pinned IP; reject every non-global DNS answer."""
    raw_host = str(hostname or "").strip().strip("[]").rstrip(".").lower()
    if not raw_host or raw_host in _LOCAL_HOSTS or raw_host.endswith(_LOCAL_SUFFIXES):
        raise ValueError("local or empty host is not allowed")
    try:
        normalized_host = raw_host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("invalid hostname") from exc

    try:
        addresses = [ipaddress.ip_address(normalized_host)]
    except ValueError:
        records = socket.getaddrinfo(
            normalized_host,
            int(port),
            type=socket.SOCK_STREAM,
            proto=socket.IPPROTO_TCP,
        )
        addresses = []
        for record in records:
            try:
                addresses.append(ipaddress.ip_address(record[4][0].split("%", 1)[0]))
            except (IndexError, TypeError, ValueError):
                continue

    unique_addresses = list(dict.fromkeys(addresses))
    if not unique_addresses or not all(address.is_global for address in unique_addresses):
        raise ValueError("host resolves to a private or reserved address")
    return normalized_host, unique_addresses[0].compressed
