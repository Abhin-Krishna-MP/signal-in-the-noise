"""HTTP boundary controls for the public research desk."""

import logging
import math
from collections import deque
from time import monotonic
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders, URL
from starlette.responses import JSONResponse

from .scanner import BYTE_LIMIT
from .schemas import DISCLOSURE

LOG = logging.getLogger(__name__)
TEXT_LIMIT = 20_000
BODY_LIMIT = BYTE_LIMIT + 64 * 1024
REQUEST_LIMIT = 10
RATE_WINDOW = 60
MAX_CLIENTS = 10_000
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def origin_tuple(url):
    origin = urlsplit(str(url))
    return origin.scheme, origin.hostname, origin.port or (443 if origin.scheme == "https" else 80)


def same_origin(scope, headers):
    site = headers.get("sec-fetch-site")
    if site is not None:
        # The browser computes this header from the public origin before a proxy terminates TLS.
        return site in {"same-origin", "none"}
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        return origin_tuple(origin) == origin_tuple(URL(scope=scope))
    except ValueError:
        return False


def error_response(status, message, headers=None):
    return JSONResponse({"message": message, "disclosure": DISCLOSURE}, status, headers=headers)


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app
        self.requests = {}
        self.next_sweep = 0

    def retry_after(self, ip):
        now = monotonic()
        cutoff = now - RATE_WINDOW
        if now >= self.next_sweep:
            self.requests = {key: times for key, times in self.requests.items() if times[-1] > cutoff}
            self.next_sweep = now + RATE_WINDOW
        if ip not in self.requests and len(self.requests) >= MAX_CLIENTS:
            return RATE_WINDOW
        times = self.requests.setdefault(ip, deque())
        while times and times[0] <= cutoff:
            times.popleft()
        if len(times) >= REQUEST_LIMIT:
            return math.ceil(times[0] + RATE_WINDOW - now)
        times.append(now)
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def secure_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                started = True
            await send(message)

        headers = Headers(scope=scope)
        try:
            if scope["method"] not in {"GET", "HEAD", "OPTIONS"} and not same_origin(scope, headers):
                await error_response(403, "This request must come from the research desk.")(scope, receive, secure_send)
                return
            if scope["method"] == "POST" and scope["path"] == "/api/inject":
                await self.inject(scope, headers, receive, secure_send)
            else:
                await self.app(scope, receive, secure_send)
        except Exception as exc:
            # Do not log request data or exception messages that could contain credentials.
            LOG.error("HTTP request failed before completion (%s)", type(exc).__name__)
            if started:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            else:
                await error_response(500, "The request could not be completed.")(scope, receive, secure_send)

    async def inject(self, scope, headers, receive, send):
        ip, _ = scope.get("client") or ("unknown", 0)
        wait = self.retry_after(ip)
        if wait is not None:
            response = error_response(429, "Too many evidence checks. Please wait and try again.",
                                      {"Retry-After": str(wait)})
            await response(scope, receive, send)
            return

        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"application/x-www-form-urlencoded", "multipart/form-data"}:
            await error_response(415, "Submit an evidence form with text, a URL, or a PDF.")(scope, receive, send)
            return

        too_large = error_response(413, "The evidence request is too large. Use a PDF of at most 3 MiB.")
        content_length = headers.get("content-length", "0")
        if not content_length.isascii() or not content_length.isdecimal():
            await error_response(400, "Invalid request size.")(scope, receive, send)
            return
        size = content_length.lstrip("0") or "0"
        if len(size) > len(str(BODY_LIMIT)) or int(size) > BODY_LIMIT:
            await too_large(scope, receive, send)
            return

        # Bound the actual bytes before Starlette begins parsing or spooling multipart uploads.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > BODY_LIMIT:
                await too_large(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            message = {"type": "http.request", "body": bytes(body), "more_body": False}
            body = None
            return message

        await self.app(scope, replay, send)
