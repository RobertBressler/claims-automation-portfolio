"""Outbound request control.

Every HTTP client in the application is created here. Each request is checked against an
allowlist of host[:port] values before it leaves the process; anything else raises
`EgressBlocked`. The allowlist is built from configuration (LLM endpoint, claims-system
simulator), never from document or model content.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx


class EgressBlocked(RuntimeError):
    pass


# Hosts on this machine: plain HTTP is acceptable. host.docker.internal is the Docker host seen from a container.
LOOPBACK = {"127.0.0.1", "localhost", "::1", "testserver", "host.docker.internal"}


def _hostport(url: httpx.URL) -> str:
    port = url.port or (443 if url.scheme == "https" else 80)
    return f"{url.host}:{port}"


def _expand(allowed: frozenset[str]) -> frozenset[str]:
    """An entry without a port allows only the standard ports 80 and 443 - never an arbitrary port."""
    out = set()
    for a in allowed:
        out.update({a} if ":" in a else {f"{a}:80", f"{a}:443"})
    return frozenset(out)


def make_guard(allowed: frozenset[str], on_block: Callable[[str], None] | None = None):
    permitted = _expand(allowed)

    def guard(request: httpx.Request) -> None:
        target = _hostport(request.url)
        reason = None
        if target not in permitted:
            reason = "is not on the allowlist"
        elif request.url.scheme != "https" and request.url.host not in LOOPBACK:
            reason = "must use https (credentials would travel in clear text)"
        if reason:
            if on_block:
                on_block(target)
            raise EgressBlocked(f"outbound request to {target!r} {reason}")
    return guard


def guarded_client(allowed: frozenset[str], *, timeout: float = 10.0, on_block=None, lib=httpx, **kw):
    """An HTTP client that refuses any destination outside `allowed`.

    `lib` is `httpx` by default; the Anthropic SDK 2.x requires the API-compatible `httpx2`.
    """
    return lib.Client(timeout=timeout, event_hooks={"request": [make_guard(allowed, on_block)]},
                      follow_redirects=False, **kw)


def guard_existing(client: httpx.Client, allowed: frozenset[str], on_block=None) -> httpx.Client:
    """Attach the same guard to an existing client (used for in-process test transports)."""
    client.event_hooks["request"].append(make_guard(allowed, on_block))
    client.follow_redirects = False
    return client
