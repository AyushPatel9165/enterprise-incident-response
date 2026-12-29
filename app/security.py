"""Protection against hostile web pages, oversized requests, and auth brute force."""
from collections import deque
import ipaddress
import logging
import threading
import time
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import config

logger = logging.getLogger("incident_response.security")

MAX_FILES_PER_UPLOAD = 20
MAX_UPLOAD_REQUEST_MB = config.MAX_UPLOAD_MB * 10
MAX_UPLOAD_REQUEST = (MAX_UPLOAD_REQUEST_MB + 1) * 1024 * 1024  # + 1 MB for multipart headers
MAX_OTHER_REQUEST = 1024 * 1024

# Extra exact hostnames to accept (optional programmatic override; prefer TRUSTED_HOSTS env var).
# localhost, IP literals, and direct TLS (without X-Forwarded-Proto) work without adding entries.
TRUSTED_HOSTS: set[str] = set()

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
HSTS_HEADER = "max-age=31536000; includeSubDomains"
DOCS_PATHS = ("/docs", "/redoc")  # FastAPI's API docs load scripts from a CDN, so they get a looser policy
DOCS_POLICY = "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"


def _parse_host_header(raw: str) -> tuple[str, int | None] | None:
    """Parse a Host header into (lowercase hostname, optional port), rejecting malformed values."""
    if not raw or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return None
    if any(ch in raw for ch in ("/", "\\", "?", "#", "@", "*")):
        return None
    try:
        parsed = urlsplit(f"//{raw}")
        hostname = (parsed.hostname or "").lower()
        port = parsed.port  # raises ValueError on invalid port
    except ValueError:
        return None
    if not hostname:
        return None
    return hostname, port


def _normalize_trusted_host(raw: str) -> str | None:
    """Validate an exact allowlisted hostname (no wildcards, schemes, paths, or credentials)."""
    entry = raw.strip().lower()
    if not entry or "*" in entry or "://" in entry:
        return None
    parsed = _parse_host_header(entry)
    if not parsed:
        return None
    return parsed[0]


def configured_trusted_hosts() -> set[str]:
    """Return validated exact hostnames from config.TRUSTED_HOSTS, RENDER_EXTERNAL_HOSTNAME, and TRUSTED_HOSTS."""
    allowed: set[str] = set()
    for raw in (*config.TRUSTED_HOSTS, *TRUSTED_HOSTS):
        host = _normalize_trusted_host(raw)
        if host:
            allowed.add(host)
        elif raw.strip():
            logger.warning("Ignoring invalid TRUSTED_HOSTS entry")
    return allowed


def _trusted_proxy_networks() -> tuple[list[ipaddress.IPv4Network | ipaddress.IPv6Network], bool]:
    """Return (parsed CIDR networks, had_entries). Invalid entries fail closed."""
    entries = config.TRUSTED_PROXY_IPS
    if not entries:
        return [], False
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in entries:
        try:
            nets.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid TRUSTED_PROXY_IPS entry")
    return nets, True


def _is_trusted_proxy_peer(client_host: str | None) -> bool:
    if not config.TRUST_PROXY_HEADERS:
        return False
    nets, had_entries = _trusted_proxy_networks()
    if not had_entries:
        return True
    if not nets or not client_host:
        return False
    try:
        peer_ip = ipaddress.ip_address(client_host)
    except ValueError:
        return False
    return any(peer_ip in net for net in nets)


def is_verified_https(headers: Headers, scheme: str, client_host: str | None = None) -> bool:
    """Return True only for direct TLS or an explicitly trusted proxy forwarding a single 'https' proto."""
    xfp_values = headers.getlist("x-forwarded-proto")
    if not xfp_values:
        return scheme == "https"
    if not _is_trusted_proxy_peer(client_host):
        return False
    normalized: list[str] = []
    for item in xfp_values:
        for part in item.split(","):
            val = part.strip().lower()
            if val:
                normalized.append(val)
    return len(normalized) == 1 and normalized[0] == "https"


def host_allowed(headers: Headers, scheme: str, client_host: str | None = None) -> bool:
    """Block DNS rebinding: reject public domains over plain HTTP unless explicitly allowlisted.

    X-Forwarded-Proto never bypasses the host allowlist: behind a reverse proxy, the exact public
    hostname must be configured via TRUSTED_HOSTS (or Render's RENDER_EXTERNAL_HOSTNAME).
    """
    if scheme == "https" and "x-forwarded-proto" not in headers:
        return True
    parsed = _parse_host_header(headers.get("host", ""))
    if not parsed:
        return False
    hostname, _ = parsed
    if hostname in configured_trusted_hosts():
        return True
    if "." not in hostname and ":" not in hostname:  # localhost or single-label container name
        return True
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return True


def _effective_port(scheme: str, port: int | None) -> int:
    if port is not None:
        return port
    return 443 if scheme == "https" else 80


def origin_allowed(headers: Headers, *, is_https: bool = False) -> bool:
    """Block cross-site or scheme-downgraded browser requests on state-changing methods."""
    origin = headers.get("origin")
    if origin is None:  # curl and scripts; browsers always send Origin on cross-site requests
        return True
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in origin):
        return False
    try:
        parsed_origin = urlsplit(origin)
        origin_scheme = parsed_origin.scheme.lower()
        origin_host = (parsed_origin.hostname or "").lower()
        origin_port = parsed_origin.port
    except ValueError:
        return False
    if origin_scheme not in ("http", "https") or not origin_host:
        return False
    if parsed_origin.username is not None or parsed_origin.password is not None:
        return False
    expected_scheme = "https" if is_https else "http"
    if origin_scheme != expected_scheme:
        return False
    parsed_host = _parse_host_header(headers.get("host", ""))
    if not parsed_host:
        return False
    req_host, req_port = parsed_host
    if origin_host != req_host:
        return False
    return _effective_port(origin_scheme, origin_port) == _effective_port(expected_scheme, req_port)


class SecurityMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = scope["path"]
        client = scope.get("client")
        client_host = client[0] if client else None
        scheme = scope.get("scheme", "http")

        verified_https = is_verified_https(headers, scheme, client_host)
        host_ok = host_allowed(headers, scheme, client_host)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                if path in DOCS_PATHS:
                    response_headers.setdefault("Content-Security-Policy", DOCS_POLICY)
                if path.startswith("/api/"):  # conversations and the audit log do not belong in any cache
                    response_headers.setdefault("Cache-Control", "no-store")
                if verified_https and host_ok:
                    response_headers.setdefault("Strict-Transport-Security", HSTS_HEADER)
                for name, value in SECURITY_HEADERS.items():
                    response_headers.setdefault(name, value)
            await send(message)

        if path == "/api/upload":
            limit, too_large = MAX_UPLOAD_REQUEST, (
                f"Upload is larger than {MAX_UPLOAD_REQUEST_MB} MB. Add fewer files at a time."
            )
        else:
            limit, too_large = MAX_OTHER_REQUEST, "Request is too large."

        refusal = None
        if not host_ok:
            refusal = 403, "This address is not allowed. Open the app by localhost, its IP address or HTTPS."
        elif scope["method"] not in ("GET", "HEAD", "OPTIONS") and not origin_allowed(headers, is_https=verified_https):
            refusal = 403, "Requests from other websites are not allowed."
        elif int(headers.get("content-length") or 0) > limit:
            refusal = 413, too_large
        if refusal:
            response = JSONResponse({"detail": refusal[1]}, status_code=refusal[0])
            await response(scope, receive, send_with_headers)
            return

        received = 0

        async def limited_receive() -> Message:  # a chunked request has no Content-Length
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413, too_large)
            return message

        await self.app(scope, limited_receive, send_with_headers)


class RateLimiter:
    """Simple thread-safe sliding-window rate limiter (in-memory, per process)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str, max_calls: int, window_seconds: int) -> int:
        """Record an attempt for key; return 0 if allowed, else Retry-After seconds."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_calls:
                return max(1, int(bucket[0] + window_seconds - now) + 1)
            bucket.append(now)
            # Opportunistic cleanup so stale keys cannot grow unbounded.
            if len(self._buckets) > 4096:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._buckets[k]
            return 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


auth_limiter = RateLimiter()


def client_ip(request) -> str:
    peer = request.client.host if request.client and request.client.host else None
    if _is_trusted_proxy_peer(peer):
        xff_values = request.headers.getlist("x-forwarded-for")
        if xff_values:
            nets, _ = _trusted_proxy_networks()
            hops = [part.strip() for item in xff_values for part in item.split(",") if part.strip()]
            for hop in reversed(hops):
                try:
                    ip = ipaddress.ip_address(hop)
                except ValueError:
                    continue
                if nets and any(ip in net for net in nets):
                    continue
                return str(ip)
    return peer or "unknown"
