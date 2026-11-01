"""Access control, rate limiting and URL safety.

Everything here reads its configuration from environment variables at call
time, so it can be changed (and tested) without re-importing the module.

  ACCESS_TOKEN        If set, every WebSocket/REST call must present it.
  ALLOWED_ORIGINS     Comma-separated CORS origins (default "*").
  ALLOW_PRIVATE_URLS  "1" disables the private-network URL guard (dev/tests only).
"""
import asyncio
import hmac
import ipaddress
import os
import socket
import logging
import time
from collections import defaultdict, deque
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)


# --------------------------------------------------
# Access token
# --------------------------------------------------

def auth_required() -> bool:
    return bool(os.getenv("ACCESS_TOKEN", ""))


def token_ok(candidate: str | None) -> bool:
    expected = os.getenv("ACCESS_TOKEN", "")
    if not expected:
        return True
    return hmac.compare_digest((candidate or "").encode(), expected.encode())


def allowed_origins() -> list[str]:
    raw = os.getenv("ALLOWED_ORIGINS", "*")
    return [o.strip() for o in raw.split(",") if o.strip()] or ["*"]


# --------------------------------------------------
# Client IP + rate limiting
# --------------------------------------------------

def client_ip(headers, client) -> str:
    """Best-effort client IP (honours X-Forwarded-For set by Render/nginx)."""
    forwarded = headers.get("x-forwarded-for", "") if headers else ""
    if forwarded:
        return forwarded.split(",")[0].strip()
    return getattr(client, "host", None) or "unknown"


class RateLimiter:
    """Sliding-window limiter: at most `limit` events per `window` seconds per key."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        hits = self._hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


# --------------------------------------------------
# URL guard (blocks SSRF-style navigation)
# --------------------------------------------------

_BLOCKED_SUFFIXES = (".localhost", ".internal", ".local", ".lan", ".home.arpa")
_BLOCKED_HOSTS = {"localhost", "metadata.google.internal", "metadata"}


def _ip_is_unsafe(ip: ipaddress._BaseAddress) -> bool:
    return (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified
    )


def check_url(url: str) -> str | None:
    """Return an error message if `url` must not be opened, else None."""
    if not isinstance(url, str) or not url.strip():
        return "URL is empty."
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return "URL is malformed."
    if parsed.scheme not in ("http", "https"):
        return f"Only http/https URLs are allowed (got '{parsed.scheme or 'none'}')."
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return "URL has no host."
    if os.getenv("ALLOW_PRIVATE_URLS") == "1":
        return None
    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
        return f"Navigation to '{host}' is blocked (private/internal host)."

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        if _ip_is_unsafe(literal):
            return f"Navigation to private address {host} is blocked."
        return None

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return None  # let the browser report the DNS failure itself
    for info in infos:
        try:
            if _ip_is_unsafe(ipaddress.ip_address(info[4][0])):
                return f"'{host}' resolves to a private address and is blocked."
        except ValueError:
            continue
    return None


async def check_url_async(url: str) -> str | None:
    return await asyncio.to_thread(check_url, url)


# --------------------------------------------------
# Network-level guard (catches redirects and subresources)
# --------------------------------------------------
# The agent-level check only sees the address the model asks for. A public site can
# redirect to http://169.254.169.254/ or http://localhost/, so every request the
# browser makes is checked as well. Results are cached per host for a minute so
# page loads stay fast.

_HOST_CACHE: dict[str, tuple[float, str | None]] = {}
_HOST_TTL = 60.0
_PASS_SCHEMES = ("data:", "blob:", "about:", "chrome:", "devtools:")


def clear_host_cache() -> None:
    _HOST_CACHE.clear()


async def check_request_url(url: str) -> str | None:
    if url.startswith(_PASS_SCHEMES):
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return "malformed URL"
    key = f"{parsed.scheme}://{parsed.hostname}|{os.getenv('ALLOW_PRIVATE_URLS', '')}"
    hit = _HOST_CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _HOST_TTL:
        return hit[1]
    result = await check_url_async(url)
    if len(_HOST_CACHE) > 2000:
        _HOST_CACHE.clear()
    _HOST_CACHE[key] = (now, result)
    return result


async def install_network_guard(context) -> None:
    """Abort any request in this browser context that targets a private/internal address.

    Chrome follows redirects internally once a request is allowed, which would let a
    public page bounce the browser to http://169.254.169.254/ or http://localhost/.
    So for page navigations the response is fetched WITHOUT following redirects, the
    Location target is checked, and the redirect is then handed to the browser, which
    sends the next hop back through this handler. Subresources are checked per host.
    """

    async def handler(route):
        request = route.request
        err = await check_request_url(request.url)
        if not err and request.resource_type == "document":
            try:
                response = await route.fetch(max_redirects=0)
            except Exception:
                await route.continue_()     # could not pre-fetch: normal handling (first hop already checked)
                return
            location = response.headers.get("location")
            if 300 <= response.status < 400 and location:
                err = await check_request_url(urljoin(request.url, location))
            if not err:
                await route.fulfill(response=response)
                return
        if err:
            logger.warning("Blocked request to %s: %s", request.url[:120], err)
            await route.abort("blockedbyclient")
        else:
            await route.continue_()

    await context.route("**/*", handler)
