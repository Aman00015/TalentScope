"""Small per-process limits for the single-worker evaluation deployment."""

from collections import Counter, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class HourlyLimit:
    def __init__(self, per_client: int, total: int) -> None:
        self.per_client, self.total = per_client, total
        self.entries: deque[tuple[float, str]] = deque()
        self.counts: Counter[str] = Counter()
        self.lock = Lock()

    def claim(self, client: str) -> None:
        with self.lock:
            now = monotonic()
            while self.entries and self.entries[0][0] <= now - 3600:
                _, expired = self.entries.popleft()
                self.counts[expired] -= 1
                if self.counts[expired] == 0:
                    del self.counts[expired]
            if len(self.entries) >= self.total or self.counts[client] >= self.per_client:
                raise HTTPException(429, "Hourly request limit reached. Try again later.")
            self.entries.append((now, client))
            self.counts[client] += 1


class LimitApiBody:
    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def send_uncached(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        if scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}:
            await self.app(scope, receive, send_uncached)
            return

        too_large = JSONResponse({"detail": "The request body is too large."}, status_code=413)
        length = Headers(scope=scope).get("content-length", "")
        if length.isdecimal() and (len(length) > 10 or int(length) > self.limit):
            await too_large(scope, receive, send_uncached)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.limit:
                await too_large(scope, receive, send_uncached)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        replayed = False

        async def receive_body():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body)}

        await self.app(scope, receive_body, send_uncached)
