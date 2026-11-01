"""Live view of the browser tab using Chrome's CDP screencast.

Chrome pushes a JPEG whenever the page visibly changes and waits for an
acknowledgement before sending the next one, so a slow client automatically
receives fewer frames instead of building up a backlog. Frames are sent as
binary WebSocket messages (no base64 overhead).
"""
import asyncio
import base64
import logging
import os
import time
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

BytesSender = Callable[[bytes], Awaitable[None]]


def streaming_enabled() -> bool:
    return os.getenv("STREAMING", "1") != "0"


class Screencaster:
    def __init__(self, session, send_bytes: BytesSender, *, quality: int | None = None, max_fps: int | None = None):
        self.session = session
        self.send_bytes = send_bytes
        self.quality = quality or int(os.getenv("STREAM_QUALITY", "60"))
        self.min_interval = 1.0 / (max_fps or int(os.getenv("STREAM_MAX_FPS", "25")))
        self.active = False            # True once frames are flowing for the current page
        self.frames = 0
        self._cdp = None
        self._page = None
        self._lock = asyncio.Lock()    # attach/detach must not interleave when tabs change quickly
        self._last = 0.0

    async def start(self) -> bool:
        self.session.on_active = self._attach
        return await self._attach(self.session.page)

    async def stop(self) -> None:
        self.session.on_active = None
        await self._detach()

    async def _detach(self) -> None:
        cdp, self._cdp, self._page = self._cdp, None, None
        self.active = False
        if cdp is not None:
            try:
                await cdp.send("Page.stopScreencast")
                await cdp.detach()
            except Exception:
                pass  # the page or browser is already gone

    async def _attach(self, page) -> bool:
        async with self._lock:
            if page is not self.session.page:      # a newer tab change superseded this request
                return False
            if page is self._page and self._cdp is not None:
                return True                        # already streaming this page
            await self._detach()
            last = None
            for attempt in range(4):
                try:
                    # Chrome only screencasts the foreground tab, and a brand-new tab
                    # is not in the foreground until we ask for it.
                    await page.bring_to_front()
                    cdp = await page.context.new_cdp_session(page)
                    cdp.on("Page.screencastFrame",
                           lambda params, c=cdp: asyncio.ensure_future(self._on_frame(c, params)))
                    await cdp.send("Page.startScreencast", {
                        "format": "jpeg", "quality": self.quality, "maxWidth": 1280, "maxHeight": 720,
                        "everyNthFrame": 1})
                    self._cdp, self._page = cdp, page
                    return True
                except Exception as exc:
                    last = exc
                    await asyncio.sleep(0.15 * (attempt + 1))
            logger.warning("Screencast unavailable, falling back to screenshots: %s", last)
            return False

    async def _on_frame(self, cdp, params: dict) -> None:
        session_id = params.get("sessionId")
        try:
            if cdp is self._cdp:  # ignore frames from a page we already left
                await self.send_bytes(base64.b64decode(params["data"]))
                self.active = True
                self.frames += 1
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)            # cap the frame rate
            self._last = time.monotonic()
        except Exception as exc:
            logger.debug("frame send failed: %s", exc)
        finally:
            try:
                await cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
            except Exception:
                pass
