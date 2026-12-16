"""Bound concurrent FFmpeg processes and cache snapshots per camera."""

import asyncio
import logging
from contextlib import suppress
from time import monotonic

_LOGGER = logging.getLogger(__name__)
_SLOTS = asyncio.Semaphore(2)
FRAME_TIMEOUT = 10
CACHE_SECONDS = 5


async def extract_frame(url: str, width: int) -> bytes | None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        url,
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-1",
        "-q:v",
        "2",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), FRAME_TIMEOUT)
        return stdout if proc.returncode == 0 else None
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.communicate()


class Preview:
    def __init__(self, url):
        self._url = url
        self._lock = asyncio.Lock()
        self._expires = 0.0
        self._width = None
        self._image = None

    async def image(self, width=None):
        width = min(width, 1920) if width and width > 0 else 640
        async with self._lock:
            if self._width == width and monotonic() < self._expires:
                return self._image
            try:
                async with _SLOTS:
                    url = await self._url() if callable(self._url) else self._url
                    frame = await extract_frame(url, width)
            except (TimeoutError, OSError) as err:
                _LOGGER.warning("Snapshot failed (%s)", type(err).__name__)
                frame = None
            if frame:
                self._image = frame
            self._width = width
            self._expires = monotonic() + CACHE_SECONDS
            return self._image
