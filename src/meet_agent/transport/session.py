"""MeetTransport — high-level session orchestrator.

Ties together RecallClient, AudioStreamReader, and WebhookServer
into a single interface for joining a Google Meet call and
interacting with it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Callable, Awaitable

import uvicorn

from ..config import settings
from .audio_stream import AudioChunk, AudioStreamReader
from .client import RecallClient
from .models import (
    AutomaticAudioOutput,
    AudioData,
    BotResponse,
    BotStatus,
    BotStatusEvent,
    CreateBotRequest,
    InCallRecording,
    RealTimeEndpoint,
    RealTimeEndpointType,
    RecordingConfig,
    TranscriptConfig,
    TranscriptEvent,
)
from .webhook import WebhookServer

logger = logging.getLogger(__name__)

TranscriptHandler = Callable[[TranscriptEvent], Awaitable[None]]
AudioHandler = Callable[[AudioChunk], Awaitable[None]]
StatusHandler = Callable[[BotStatusEvent], Awaitable[None]]


class MeetTransport:
    """Manages the full lifecycle of an AI bot inside a Google Meet call.

    Usage::

        transport = MeetTransport()

        transport.on_transcript = handle_transcript
        transport.on_audio = handle_audio
        transport.on_status_change = handle_status

        bot_id = await transport.join("https://meet.google.com/abc-defg-hij")
        # ... bot is now live in the meeting ...

        await transport.send_speech(base64_mp3_string)
        await transport.send_chat("Hello everyone!")

        await transport.leave()
    """

    def __init__(self) -> None:
        self._client = RecallClient()
        self._webhook = WebhookServer()
        self._audio_reader: AudioStreamReader | None = None

        self._bot_id: str | None = None
        self._bot_status: str = ""
        self._server_task: asyncio.Task | None = None
        self._audio_task: asyncio.Task | None = None

        # user-facing callbacks
        self._transcript_cb: TranscriptHandler | None = None
        self._audio_cb: AudioHandler | None = None
        self._status_cb: StatusHandler | None = None

        # internal event — signals when bot reaches a "ready" state
        self._ready_event = asyncio.Event()

    # ── callback properties ────────────────────────────────────

    @property
    def on_transcript(self) -> TranscriptHandler | None:
        return self._transcript_cb

    @on_transcript.setter
    def on_transcript(self, cb: TranscriptHandler | None) -> None:
        self._transcript_cb = cb

    @property
    def on_audio(self) -> AudioHandler | None:
        return self._audio_cb

    @on_audio.setter
    def on_audio(self, cb: AudioHandler | None) -> None:
        self._audio_cb = cb

    @property
    def on_status_change(self) -> StatusHandler | None:
        return self._status_cb

    @on_status_change.setter
    def on_status_change(self, cb: StatusHandler | None) -> None:
        self._status_cb = cb

    @property
    def bot_id(self) -> str | None:
        return self._bot_id

    @property
    def bot_status(self) -> str:
        return self._bot_status

    # ── public API ─────────────────────────────────────────────

    async def join(
        self,
        meet_url: str,
        *,
        greeting_audio_b64: str | None = None,
    ) -> str:
        """Create a Recall bot and send it into the Google Meet call.

        Args:
            meet_url: Full Google Meet URL (https://meet.google.com/...).
            greeting_audio_b64: Optional base64 MP3 to play on join
                (e.g. "I have joined and started recording").

        Returns:
            The bot ID assigned by Recall AI.
        """
        # 1. Start webhook server
        await self._start_webhook_server()

        # 2. Build the create-bot request
        auto_audio = None
        if greeting_audio_b64:
            auto_audio = AutomaticAudioOutput(
                in_call_recording=InCallRecording(
                    data=AudioData(b64_data=greeting_audio_b64),
                ),
            )

        realtime_endpoints = [
            RealTimeEndpoint(
                type=RealTimeEndpointType.WEBHOOK,
                url=settings.webhook_transcription_url,
                events=["transcript.data", "transcript.partial_data"],
            ),
        ]

        request = CreateBotRequest(
            meeting_url=meet_url,
            bot_name=settings.bot_name,
            automatic_audio_output=auto_audio,
            recording_config=RecordingConfig(
                transcript=TranscriptConfig(),
                realtime_endpoints=realtime_endpoints,
            ),
        )

        # 3. Create the bot via Recall API
        logger.info("Creating Recall bot for %s ...", meet_url)
        bot: BotResponse = await self._client.create_bot(request)
        self._bot_id = bot.id
        self._bot_status = bot.latest_status or BotStatus.JOINING_CALL
        logger.info("Bot created: id=%s status=%s", bot.id, bot.latest_status)

        return bot.id

    async def send_speech(self, audio_b64: str) -> None:
        """Send base64-encoded MP3 audio into the meeting."""
        if not self._bot_id:
            raise RuntimeError("Bot has not joined a meeting yet")
        await self._client.send_audio(self._bot_id, audio_b64)

    async def send_chat(self, message: str) -> None:
        """Send a text message to the meeting chat."""
        if not self._bot_id:
            raise RuntimeError("Bot has not joined a meeting yet")
        await self._client.send_chat_message(self._bot_id, message)

    async def leave(self) -> None:
        """Gracefully remove the bot from the meeting and clean up."""
        if self._bot_id:
            logger.info("Leaving meeting (bot=%s) ...", self._bot_id)
            try:
                await self._client.leave_call(self._bot_id)
            except Exception:
                logger.exception("Error leaving call")

        await self._cleanup()

    async def poll_status(self) -> BotResponse:
        """Fetch the current bot state from Recall API."""
        if not self._bot_id:
            raise RuntimeError("Bot has not joined a meeting yet")
        bot = await self._client.get_bot(self._bot_id)
        self._bot_status = bot.latest_status or self._bot_status
        return bot

    # ── internal: webhook server ───────────────────────────────

    async def _start_webhook_server(self) -> None:
        self._webhook.on_status_change = self._handle_status
        self._webhook.on_transcript = self._handle_transcript

        config = uvicorn.Config(
            self._webhook.app,
            host="0.0.0.0",
            port=settings.webhook_port,
            log_level="info",
        )
        server = uvicorn.Server(config)
        self._server_task = asyncio.create_task(server.serve())
        # Give uvicorn a moment to bind
        await asyncio.sleep(0.5)
        logger.info("Webhook server started on port %d", settings.webhook_port)

    # ── internal: event handlers ───────────────────────────────

    async def _handle_status(self, event: BotStatusEvent) -> None:
        self._bot_status = event.data.code
        logger.info("Bot status -> %s (sub=%s)", event.data.code, event.data.sub_code)

        if event.data.code in (
            BotStatus.IN_CALL_RECORDING,
            BotStatus.IN_CALL_NOT_RECORDING,
        ):
            self._ready_event.set()

        if self._status_cb:
            await self._status_cb(event)

    async def _handle_transcript(self, event: TranscriptEvent) -> None:
        if self._transcript_cb:
            await self._transcript_cb(event)

    # ── internal: cleanup ──────────────────────────────────────

    async def _cleanup(self) -> None:
        if self._audio_reader:
            await self._audio_reader.stop()
        if self._audio_task:
            self._audio_task.cancel()
        if self._server_task:
            self._server_task.cancel()
        await self._client.close()
        logger.info("MeetTransport cleaned up")
