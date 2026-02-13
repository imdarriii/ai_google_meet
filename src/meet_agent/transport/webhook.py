"""FastAPI webhook server receiving Recall AI events."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Awaitable

from fastapi import FastAPI, Request, Response

from .models import (
    BotStatusEvent,
    TranscriptEvent,
)

logger = logging.getLogger(__name__)

StatusCallback = Callable[[BotStatusEvent], Awaitable[None]]
TranscriptCallback = Callable[[TranscriptEvent], Awaitable[None]]


class WebhookServer:
    """Lightweight FastAPI app that receives Recall AI webhooks.

    Usage::

        server = WebhookServer()
        server.on_status_change = my_status_handler
        server.on_transcript = my_transcript_handler

        # Run with uvicorn (managed by MeetTransport)
        # uvicorn.run(server.app, port=8080)
    """

    def __init__(self) -> None:
        self.app = FastAPI(title="Meet Agent Webhooks", docs_url=None)
        self._status_cb: StatusCallback | None = None
        self._transcript_cb: TranscriptCallback | None = None
        self._setup_routes()

    # ── callback properties ────────────────────────────────────

    @property
    def on_status_change(self) -> StatusCallback | None:
        return self._status_cb

    @on_status_change.setter
    def on_status_change(self, cb: StatusCallback | None) -> None:
        self._status_cb = cb

    @property
    def on_transcript(self) -> TranscriptCallback | None:
        return self._transcript_cb

    @on_transcript.setter
    def on_transcript(self, cb: TranscriptCallback | None) -> None:
        self._transcript_cb = cb

    # ── routes ─────────────────────────────────────────────────

    def _setup_routes(self) -> None:
        @self.app.post("/webhook/bot-status")
        async def bot_status(request: Request) -> Response:
            body: dict[str, Any] = await request.json()
            logger.info("Bot status webhook: %s", body)
            try:
                event = BotStatusEvent.model_validate(body)
                if self._status_cb:
                    asyncio.create_task(self._status_cb(event))
            except Exception:
                logger.exception("Failed to parse bot status event")
            return Response(status_code=200)

        @self.app.post("/webhook/transcription")
        async def transcription(request: Request) -> Response:
            body: dict[str, Any] = await request.json()
            logger.info(">>> TRANSCRIPT RECEIVED: %s", body)
            try:
                event = TranscriptEvent.model_validate(body)
                if self._transcript_cb:
                    asyncio.create_task(self._transcript_cb(event))
            except Exception:
                logger.exception("Failed to parse transcript event")
            return Response(status_code=200)

        @self.app.get("/health")
        async def health() -> dict[str, str]:
            return {"status": "ok"}
