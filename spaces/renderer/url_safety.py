"""Public URL validation for browser navigation and intercepted requests."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import urllib.parse


async def normalize_public_http_url(raw_url: str) -> str:
    """Return a normalized public HTTP(S) URL or raise ValueError."""
    try:
        parsed = urllib.parse.urlsplit((raw_url or "").strip())
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Enter a valid public web URL.") from exc

    allowed_port = 80 if scheme == "http" else 443
    if (
        scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, allowed_port}
        or hostname == "localhost"
        or hostname.endswith((".localhost", ".local", ".internal", ".test", ".lan"))
    ):
        raise ValueError("Only public HTTP or HTTPS page URLs are supported.")

    try:
        addresses = [ipaddress.ip_address(hostname)]
    except ValueError:
        try:
            infos = await asyncio.wait_for(
                asyncio.to_thread(
                    socket.getaddrinfo,
                    hostname,
                    port or allowed_port,
                    type=socket.SOCK_STREAM,
                ),
                timeout=3.0,
            )
        except Exception as exc:
            raise ValueError("The page host could not be resolved.") from exc
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except (IndexError, ValueError):
                continue

    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private and local network addresses cannot be fetched.")

    return urllib.parse.urlunsplit(parsed._replace(fragment=""))
