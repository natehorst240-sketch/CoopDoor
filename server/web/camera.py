"""Time-limited camera access through go2rtc.

Battery cameras drain while streaming, so viewing is granted in windows:
POST /api/camera/start returns a ticket valid for CAMERA_SECONDS. The WebSocket
proxy to go2rtc accepts only a live ticket and closes the stream when it
expires. Expired tickets cannot reconnect, so the player's automatic
reconnect cannot keep the camera awake. go2rtc itself is not exposed; only its
two player scripts and the one configured stream are reachable through here.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import Optional

log = logging.getLogger("coopweb.camera")

# go2rtc player files the page loads (video-stream.js imports video-rtc.js).
PLAYER_FILES = {"video-stream.js", "video-rtc.js"}


class Tickets:
    def __init__(self, seconds: int) -> None:
        self.seconds = seconds
        self._t: dict[str, float] = {}

    def issue(self, now: Optional[float] = None) -> tuple[str, float]:
        now = time.time() if now is None else now
        self._t = {k: v for k, v in self._t.items() if v > now}  # drop expired
        tid = secrets.token_urlsafe(16)
        self._t[tid] = now + self.seconds
        return tid, self._t[tid]

    def remaining(self, tid: Optional[str], now: Optional[float] = None) -> float:
        now = time.time() if now is None else now
        exp = self._t.get(tid or "")
        return max(0.0, exp - now) if exp else 0.0

    def revoke(self, tid: str) -> None:
        self._t.pop(tid, None)


async def pipe_websocket(client, upstream_url: str, seconds: float) -> str:
    """Relay text and binary frames both ways until either side closes or time runs out.
    Returns the reason the relay ended."""
    from websockets.asyncio.client import connect

    async with connect(upstream_url, max_size=None, open_timeout=10) as up:

        async def client_to_up():
            while True:
                msg = await client.receive()
                if msg["type"] == "websocket.disconnect":
                    return "client closed"
                if msg.get("text") is not None:
                    await up.send(msg["text"])
                elif msg.get("bytes") is not None:
                    await up.send(msg["bytes"])

        async def up_to_client():
            async for m in up:
                if isinstance(m, str):
                    await client.send_text(m)
                else:
                    await client.send_bytes(m)
            return "camera closed"

        async def limit():
            await asyncio.sleep(seconds)
            return "time limit"

        tasks = [asyncio.create_task(c()) for c in (client_to_up, up_to_client, limit)]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        reason = "error"
        for t in done:
            if not t.cancelled() and t.exception() is None:
                reason = t.result()
            elif not t.cancelled():
                log.warning("camera relay ended: %r", t.exception())
        return reason
