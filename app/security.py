"""Protection against hostile web pages, oversized requests, and auth brute force."""
from collections import deque
import ipaddress
import threading
import time
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import config

MAX_FILES_PER_UPLOAD = 20
MAX_UPLOAD_REQUEST_MB = config.MAX_UPLOAD_MB * 10
MAX_UPLOAD_REQUEST = (MAX_UPLOAD_REQUEST_MB + 1) * 1024 * 1024  # + 1 MB for multipart headers
MAX_OTHER_REQUEST = 1024 * 1024

# Extra host names to accept over plain HTTP. localhost, IP addresses and HTTPS work without this.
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


def host_allowed(headers: Headers, scheme: str) -> bool:
    """Block "DNS rebinding": a web page pointing its own domain name at this machine to read data.

    That needs a public domain name and plain HTTP (over HTTPS the certificate would not match).
    A page can send X-Forwarded-Proto itself, so a request carrying it does not count as HTTPS.
    """
    if scheme == "https" and "x-forwarded-proto" not in headers:
        return True
    host = headers.get("host", "").lower()
    if host in TRUSTED_HOSTS:
        return True
    try:
        name = urlsplit(f"//{host}").hostname or ""
        if "." not in name and ":" not in name:  # localhost or a computer name, never a public domain
            return True
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def origin_allowed(headers: Headers) -> bool:
    """Block other websites from sending chats or uploads through the visitor's browser."""
    origin = headers.get("origin")
    if origin is None:  # curl and scripts; browsers always send it on cross-site requests
        return True
    try:
        netloc = urlsplit(origin).netloc.lower()
    except ValueError:
        return False
    return netloc != "" and (netloc == headers.get("host", "").lower() or netloc in TRUSTED_HOSTS)


class SecurityMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = scope["path"]

        is_verified_https = scope.get("scheme", "http") == "https" and "x-forwarded-proto" not in headers

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                if path in DOCS_PATHS:
                    response_headers.setdefault("Content-Security-Policy", DOCS_POLICY)
                if path.startswith("/api/"):  # conversations and the audit log do not belong in any cache
                    response_headers.setdefault("Cache-Control", "no-store")
                if is_verified_https:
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
        if not host_allowed(headers, scope.get("scheme", "http")):
            refusal = 403, "This address is not allowed. Open the app by localhost, its IP address or HTTPS."
        elif scope["method"] not in ("GET", "HEAD", "OPTIONS") and not origin_allowed(headers):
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
    return request.client.host if request.client and request.client.host else "unknown"
