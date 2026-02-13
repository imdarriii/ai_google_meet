"""WebSocket client for receiving real-time audio from Recall AI."""

from __future__ import annotations

import asyncio
import logging
import struct
from dataclasses import dataclass
from typing import AsyncIterator, Callable, Awaitable

import websockets
from websockets.asyncio.client import ClientConnection

logger = logging.getLogger(__name__)

# Recall audio spec: S16LE, 16 kHz, mono
SAMPLE_RATE = 16_000
SAMPLE_WIDTH = 2  # 16-bit = 2 bytes
CHANNELS = 1

_MAX_RETRIES = 30
_RETRY_DELAY = 3  # seconds (per Recall spec)


@dataclass(slots=True)
class AudioChunk:
    """A chunk of raw PCM audio from one participant."""

    participant_id: int | None
    pcm_data: bytes  # S16LE, 16 kHz, mono


AudioCallback = Callable[[AudioChunk], Awaitable[None]]


class AudioStreamReader:
    """Connects to a Recall AI WebSocket endpoint and yields audio chunks.

    Usage::

        reader = AudioStreamReader(ws_url, separate_streams=True)

        # Option A: async iterator
        async for chunk in reader:
            process(chunk.pcm_data)

        # Option B: callback
        reader.on_audio = my_callback
        await reader.run()
    """

    def __init__(
        self,
        ws_url: str,
        *,
        separate_streams: bool = True,
    ) -> None:
        self._ws_url = ws_url
        self._separate_streams = separate_streams
        self._callback: AudioCallback | None = None
        self._running = False
        self._ws: ClientConnection | None = None
        self._queue: asyncio.Queue[AudioChunk | None] = asyncio.Queue()

    @property
    def on_audio(self) -> AudioCallback | None:
        return self._callback

    @on_audio.setter
    def on_audio(self, cb: AudioCallback | None) -> None:
        self._callback = cb

    # ── public API ─────────────────────────────────────────────

    async def run(self) -> None:
        """Connect and start receiving audio. Blocks until stopped."""
        self._running = True
        retries = 0

        while self._running and retries < _MAX_RETRIES:
            try:
                async with websockets.connect(self._ws_url) as ws:
                    self._ws = ws
                    retries = 0  # reset on successful connect
                    logger.info("Audio WebSocket connected: %s", self._ws_url)

                    async for message in ws:
                        if not self._running:
                            break
                        if isinstance(message, bytes):
                            chunk = self._parse_binary(message)
                            if self._callback:
                                await self._callback(chunk)
                            await self._queue.put(chunk)

            except websockets.ConnectionClosed as exc:
                logger.warning("Audio WS closed: %s", exc)
            except Exception as exc:
                logger.warning("Audio WS error: %s", exc)

            if self._running:
                retries += 1
                logger.info(
                    "Audio WS reconnecting %d/%d in %ds...",
                    retries,
                    _MAX_RETRIES,
                    _RETRY_DELAY,
                )
                await asyncio.sleep(_RETRY_DELAY)

        self._running = False
        await self._queue.put(None)  # sentinel to unblock iterators
        logger.info("Audio stream stopped")

    async def stop(self) -> None:
        """Gracefully shut down the reader."""
        self._running = False
        if self._ws:
            await self._ws.close()

    def __aiter__(self) -> AsyncIterator[AudioChunk]:
        return self

    async def __anext__(self) -> AudioChunk:
        chunk = await self._queue.get()
        if chunk is None:
            raise StopAsyncIteration
        return chunk

    # ── internals ──────────────────────────────────────────────

    def _parse_binary(self, data: bytes) -> AudioChunk:
        """Parse a binary WebSocket message into an AudioChunk.

        When separate_streams is enabled the first 4 bytes are a
        little-endian uint32 participant ID, followed by raw S16LE PCM.
        """
        if self._separate_streams and len(data) > 4:
            participant_id = struct.unpack("<I", data[:4])[0]
            pcm = data[4:]
        else:
            participant_id = None
            pcm = data

        return AudioChunk(participant_id=participant_id, pcm_data=pcm)
