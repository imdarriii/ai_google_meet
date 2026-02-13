"""Main agent: Recall (WebSocket audio in) → OpenAI Realtime → Recall REST API audio out.

Audio output uses Recall's output_audio REST API:
- PCM from OpenAI → ffmpeg → MP3 → base64 → POST /api/v1/bot/{id}/output_audio/
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import httpx
import imageio_ffmpeg
import uvicorn
from pyngrok import ngrok
from fastapi import FastAPI, WebSocket, Request

from .config import settings
from .pipeline import OpenAIRealtimePipeline, should_leave
from .transport.client import RecallClient
from .transport.models import (
    AudioData,
    AutomaticAudioOutput,
    CreateBotRequest,
    InCallRecording,
    RealTimeEndpoint,
    RealTimeEndpointType,
    RecordingConfig,
)

# Silent MP3 (0.1s) — required for output_audio endpoint to work
_SILENT_MP3_B64 = "SUQzBAAAAAAAIlRTU0UAAAAOAAADTGF2ZjYxLjcuMTAwAAAAAAAAAAAAAAD/80TEAAAAA0gAAAAATEFNRTMuMTAwVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVMQU1FMy7/80TEUwAAA0gAAAAAMTAwVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVMQU1FMy7/80TEpgAAA0gAAAAAMTAwVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVMQU1FMy7/80TErAAAA0gAAAAAMTAwVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVMQU1FMy7/80TErAAAA0gAAAAAMTAwVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVX/80TErAAAA0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVX/80TErAAAA0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVU="

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("agent")

FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

# Pure filler phrases to suppress — only block unsolicited noise, not real answers
_FILLER_EXACT = [
    "got it", "no worries", "take your time", "i'm here",
    "happy to help", "sure thing", "alright", "okay",
    "no problem", "understood", "noted",
]

_FILLER_STARTS = [
    "i'm here whenever", "i'm here if", "take your time",
    "no worries", "sure, just let me know", "whenever you're ready",
    "let me know if there's anything else",
    "let me know if anything comes up",
    "just let me know when", "don't hesitate",
]


def _is_filler(text: str) -> bool:
    """Check if response is pure unsolicited filler that should be suppressed."""
    lower = text.lower().strip().rstrip("!.")
    # Exact short fillers
    if lower in _FILLER_EXACT:
        return True
    # Responses that start with filler patterns
    for pattern in _FILLER_STARTS:
        if lower.startswith(pattern):
            return True
    return False


def _pcm_to_mp3_b64(pcm: bytes, sample_rate: int = 24000) -> str:
    """Convert PCM S16LE mono to MP3, return base64 string."""
    proc = subprocess.run(
        [
            FFMPEG_PATH,
            "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
            "-codec:a", "libmp3lame", "-b:a", "48k", "-f", "mp3", "pipe:1",
        ],
        input=pcm,
        capture_output=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg error: {proc.stderr.decode()[:200]}")
    return base64.b64encode(proc.stdout).decode("ascii")


class MeetAgent:
    """AI agent that joins Google Meet, listens via audio, and responds."""

    def __init__(self, meet_url: str) -> None:
        self.meet_url = meet_url
        self.recall = RecallClient()
        self.pipeline = OpenAIRealtimePipeline()

        self.bot_id: str | None = None
        self._leave_event = asyncio.Event()
        self._active_ws_id: int = 0

        # Audio output buffer — accumulate PCM chunks, send as MP3 when done
        self._audio_buffer = bytearray()

        # Echo prevention: mute input while bot is speaking
        self._speaking = False

        # Recording state (starts recording by default)
        self._recording = True

        # Don't process audio until bot is admitted
        self._admitted = False

        # Block all callbacks during leave sequence
        self._leaving = False

        # Chat polling: track already-seen message IDs
        self._seen_chat_ids: set[str] = set()

        self._app = FastAPI(title="Meet Agent")
        self._setup_routes()

    # ── routes ────────────────────────────────────────────────────

    def _setup_routes(self) -> None:
        @self._app.websocket("/ws/audio")
        async def audio_ws(websocket: WebSocket):
            await self._handle_audio_ws(websocket)

        @self._app.post("/webhook/chat")
        async def chat_webhook(request: Request):
            body = await request.json()
            logger.info(">>> Chat webhook received: %s", str(body)[:300])
            asyncio.create_task(self._handle_chat_webhook(body))
            return {"status": "ok"}

        @self._app.get("/health")
        async def health():
            return {"status": "ok"}

    # ── WebSocket: audio IN from Recall ──────────────────────────

    async def _handle_audio_ws(self, websocket: WebSocket) -> None:
        """Receive raw audio from Recall and forward to OpenAI."""
        await websocket.accept()
        ws_id = id(websocket)
        self._active_ws_id = ws_id
        logger.info(">>> Recall audio stream connected (ws=%d)", ws_id)

        chunks = 0
        total_bytes = 0

        try:
            while True:
                if self._active_ws_id != ws_id:
                    logger.info("WS %d superseded, stopping", ws_id)
                    break

                data = await websocket.receive()

                if "text" in data and data["text"]:
                    try:
                        msg = json.loads(data["text"])
                        event = msg.get("event", "")

                        if event == "audio_mixed_raw.data":
                            b64_audio = msg["data"]["data"]["buffer"]
                            pcm = base64.b64decode(b64_audio)
                            chunks += 1
                            total_bytes += len(pcm)

                            # Skip input until admitted + echo prevention
                            if self._admitted and not self._speaking:
                                await self.pipeline.send_audio(pcm)

                            if chunks % 100 == 1:
                                logger.info(
                                    "Audio IN: %d chunks, %d KB → OpenAI",
                                    chunks, total_bytes // 1024,
                                )
                        else:
                            logger.info("WS event: %s", event or data["text"][:200])

                    except (json.JSONDecodeError, KeyError):
                        logger.info("WS text: %s", data["text"][:200])

                elif "bytes" in data and data["bytes"]:
                    chunks += 1
                    total_bytes += len(data["bytes"])
                    await self.pipeline.send_audio(data["bytes"])

        except Exception as e:
            logger.info("Audio IN WebSocket closed: %s", e)
        finally:
            logger.info(
                "Audio IN ended (ws=%d): %d chunks, %d KB",
                ws_id, chunks, total_bytes // 1024,
            )

    # ── OpenAI callbacks ──────────────────────────────────────────

    async def _on_audio_chunk(self, pcm_data: bytes) -> None:
        """Accumulate PCM audio chunks for the current response."""
        if self._leaving:
            return
        self._speaking = True
        self._audio_buffer.extend(pcm_data)

    async def _on_interrupted(self) -> None:
        """User started speaking — discard accumulated audio."""
        self._audio_buffer.clear()
        self._speaking = False
        logger.info("Interrupted — audio buffer cleared")

    async def _on_turn_text(self, text: str) -> None:
        """Response complete — convert PCM to MP3 and send to meeting."""
        if self._leaving:
            self._audio_buffer.clear()
            self._speaking = False
            return

        pcm = bytes(self._audio_buffer)
        self._audio_buffer.clear()

        # Filter out filler responses
        if text and _is_filler(text):
            logger.info("Filtered filler: %s", text[:80])
            self._speaking = False
            return

        # Send audio via Recall REST API
        if self.bot_id and pcm:
            try:
                loop = asyncio.get_event_loop()
                mp3_b64 = await loop.run_in_executor(None, _pcm_to_mp3_b64, pcm)
                await self.recall.send_audio(self.bot_id, mp3_b64)
                duration = len(pcm) / (24000 * 2)
                logger.info("Audio sent: %d KB PCM → MP3 (%.1fs)", len(pcm) // 1024, duration)

                # Unmute after playback + extra buffer to avoid echo
                # (Recall sends bot's own audio back, causing double replies)
                unmute_delay = min(duration + 2.5, 30.0)
                async def _unmute(delay=unmute_delay):
                    await asyncio.sleep(delay)
                    # Clear OpenAI input buffer to discard echo that arrived while speaking
                    await self.pipeline.cancel_input_audio()
                    self._speaking = False
                asyncio.create_task(_unmute())
            except Exception:
                logger.exception("Failed to send audio")
                self._speaking = False
        else:
            self._speaking = False

        # Send text to chat
        if self.bot_id and text:
            try:
                await self.recall.send_chat_message(self.bot_id, text)
                logger.info("Chat sent: %s", text[:80])
            except Exception:
                logger.exception("Failed to send chat message")

    async def _handle_chat_webhook(self, body: dict) -> None:
        """Handle incoming chat message webhook from Recall."""
        try:
            event = body.get("event", "")
            if event != "participant_events.chat_message":
                logger.info("Chat webhook: ignoring event '%s'", event)
                return

            # Recall payload: body["data"]["data"]["participant"] and body["data"]["data"]["data"]["text"]
            outer_data = body.get("data", {})
            inner_data = outer_data.get("data", {})
            participant = inner_data.get("participant", {})
            sender_name = participant.get("name", "Unknown")
            chat_content = inner_data.get("data", {})
            text = chat_content.get("text", "")

            if not text:
                return

            await self._reply_to_chat(sender_name, text)
        except Exception:
            logger.exception("Failed to handle chat webhook")

    async def _reply_to_chat(self, sender_name: str, text: str) -> None:
        """Generate a text-only reply to a chat message and send it."""
        if self._leaving:
            return

        # Deduplicate: use sender+text as key
        dedup_key = f"{sender_name}:{text}"
        if dedup_key in self._seen_chat_ids:
            return
        self._seen_chat_ids.add(dedup_key)

        logger.info("Chat from %s: %s", sender_name, text[:100])

        try:
            reply = await self.pipeline.chat_reply(text)
            logger.info("Chat reply: %s", reply[:100])

            if self.bot_id and reply:
                formatted = f"Re: {text[:80]} — {reply}"
                await self.recall.send_chat_message(self.bot_id, formatted)
                logger.info("Chat sent (text-only): %s", formatted[:120])
        except Exception:
            logger.exception("Failed to reply to chat")

    async def _poll_chat_messages(self) -> None:
        """Poll Recall API for new chat messages as a fallback if webhooks fail."""
        logger.info("Chat polling started (every 3s)")
        first_poll = True
        while not self._leaving and self.bot_id:
            try:
                raw = await self.recall.get_chat_messages(self.bot_id)

                # Handle both list and paginated {"results": [...]} formats
                if isinstance(raw, dict):
                    messages = raw.get("results", [])
                else:
                    messages = raw

                if first_poll:
                    logger.info("Chat poll response type=%s, count=%d", type(raw).__name__, len(messages))
                    # Mark existing messages as seen on first poll (don't reply to old ones)
                    for msg in messages:
                        msg_id = str(msg.get("id", id(msg)))
                        self._seen_chat_ids.add(msg_id)
                        # Also add dedup key
                        sender = msg.get("sender", msg.get("participant", {}))
                        sender_name = sender.get("name", "Unknown")
                        text = msg.get("text", msg.get("message", ""))
                        if text:
                            self._seen_chat_ids.add(f"{sender_name}:{text}")
                    first_poll = False
                else:
                    for msg in messages:
                        msg_id = str(msg.get("id", id(msg)))
                        if msg_id in self._seen_chat_ids:
                            continue
                        self._seen_chat_ids.add(msg_id)

                        sender = msg.get("sender", msg.get("participant", {}))
                        sender_name = sender.get("name", "Unknown")
                        text = msg.get("text", msg.get("message", ""))

                        # Skip bot's own messages
                        is_bot = sender.get("is_bot", False)
                        if is_bot or not text:
                            continue

                        logger.info("Chat poll found: %s: %s", sender_name, text[:100])
                        asyncio.create_task(self._reply_to_chat(sender_name, text))
            except httpx.HTTPStatusError as e:
                if first_poll:
                    logger.warning("Chat poll endpoint error: %s (polling disabled)", e)
                    return
            except Exception:
                if first_poll:
                    logger.warning("Chat poll failed — endpoint may not exist")
                    return

            await asyncio.sleep(3)

    async def _on_search_result(self, results: str) -> None:
        """Send search results with URLs to chat."""
        if self._leaving:
            return
        if self.bot_id and results:
            try:
                await self.recall.send_chat_message(self.bot_id, results)
                logger.info("Search results sent to chat")
            except Exception:
                logger.exception("Failed to send search results to chat")

    async def _on_heard(self, text: str) -> None:
        """Called when OpenAI transcribes what someone said."""
        logger.info("[Participant]: %s", text)
        lower = text.lower()

        # Stop recording command (does NOT mean leave)
        if self._recording and self.bot_id:
            if any(p in lower for p in [
                "stop recording", "stop the recording", "stop record",
                "finish recording", "finish the recording",
                "end recording", "end the recording",
                "pause recording", "pause the recording",
                "стоп запись", "хватит снимать", "останови запись",
                "закончи запись", "прекрати запись",
            ]):
                # Do NOT call recall.pause_recording() — it kills the audio
                # WebSocket stream and makes the bot deaf. Just set the local flag.
                self._recording = False
                logger.info("Recording STOPPED (local flag only — audio stream preserved)")

        if should_leave(text):
            logger.info("Leave command detected!")
            self._leaving = True
            self._audio_buffer.clear()
            self._speaking = False
            # Cancel any in-flight OpenAI response
            asyncio.create_task(self.pipeline.cancel_response())
            self._leave_event.set()

    # ── recording download ─────────────────────────────────────

    async def _download_recording(self) -> None:
        """Download the meeting recording to local folder."""
        recordings_dir = Path(r"C:\Users\RedmiBook\Desktop\ai_recordings")
        recordings_dir.mkdir(exist_ok=True)

        # Recall needs time to process the recording
        for wait in range(12):
            try:
                await asyncio.sleep(15)
                logger.info("Checking for recording... (attempt %d/12)", wait + 1)
                bot_info = await self.recall.get_bot(self.bot_id)

                if not bot_info.recordings:
                    continue

                for rec in bot_info.recordings:
                    rec_status = rec.get("status", {}).get("code", "")
                    if rec_status != "done":
                        continue
                    dl_url = (
                        rec.get("media_shortcuts", {})
                        .get("video_mixed", {})
                        .get("data", {})
                        .get("download_url", "")
                    )
                    if not dl_url:
                        continue

                    # Download the file
                    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                    filename = f"meeting_{timestamp}.mp4"
                    filepath = recordings_dir / filename

                    logger.info("Downloading recording...")
                    async with httpx.AsyncClient(timeout=120.0) as client:
                        resp = await client.get(dl_url)
                        resp.raise_for_status()
                        filepath.write_bytes(resp.content)

                    size_mb = filepath.stat().st_size / (1024 * 1024)
                    logger.info("Recording saved: %s (%.1f MB)", filepath, size_mb)
                    print(f"\nRecording saved: {filepath} ({size_mb:.1f} MB)\n")
                    return

            except Exception as e:
                logger.warning("Recording download attempt %d failed: %s", wait + 1, e)

        logger.info("Recording not ready yet — check Recall dashboard later")

    # ── main lifecycle ────────────────────────────────────────────

    async def run(self) -> None:
        """Full lifecycle: ngrok → OpenAI → server → bot → converse → leave."""
        tunnel = None
        try:
            # 1. Start ngrok
            logger.info("Starting ngrok on port %d ...", settings.webhook_port)
            tunnel = ngrok.connect(settings.webhook_port, "http")
            public_url = tunnel.public_url.replace("http://", "https://")
            ws_url = public_url.replace("https://", "wss://")
            logger.info("ngrok: %s", public_url)

            # 2. Start HTTP/WS server
            server = uvicorn.Server(uvicorn.Config(
                self._app,
                host="0.0.0.0",
                port=settings.webhook_port,
                log_level="warning",
            ))
            server_task = asyncio.create_task(server.serve())
            await asyncio.sleep(1)

            # 3. Connect OpenAI Realtime
            self.pipeline.on_audio_chunk = self._on_audio_chunk
            self.pipeline.on_turn_text = self._on_turn_text
            self.pipeline.on_transcript = self._on_heard
            self.pipeline.on_interrupted = self._on_interrupted
            self.pipeline.on_search_result = self._on_search_result
            await self.pipeline.connect()

            # 4. Create Recall bot (audio IN via WebSocket, audio OUT via REST API)
            request = CreateBotRequest(
                meeting_url=self.meet_url,
                bot_name=settings.bot_name,
                automatic_audio_output=AutomaticAudioOutput(
                    in_call_recording=InCallRecording(
                        data=AudioData(kind="mp3", b64_data=_SILENT_MP3_B64),
                    ),
                ),
                recording_config=RecordingConfig(
                    video_mixed_mp4={},
                    audio_mixed_raw={},
                    realtime_endpoints=[
                        RealTimeEndpoint(
                            type=RealTimeEndpointType.WEBSOCKET,
                            url=f"{ws_url}/ws/audio",
                            events=["audio_mixed_raw.data"],
                        ),
                        RealTimeEndpoint(
                            type=RealTimeEndpointType.WEBHOOK,
                            url=f"{public_url}/webhook/chat",
                            events=["participant_events.chat_message"],
                        ),
                    ],
                ),
            )
            logger.info("Creating bot for %s ...", self.meet_url)
            bot = await self.recall.create_bot(request)
            self.bot_id = bot.id
            logger.info("Bot created: %s", bot.id)

            print()
            print("=" * 50)
            print("  AI AGENT IS JOINING THE MEETING")
            print("  1. Go to Meet and ADMIT the bot")
            print("  2. Speak — the bot will listen and respond!")
            print("  Say 'leave the call' to end the session.")
            print("  Press Ctrl+C to stop.")
            print("=" * 50)
            print()

            # 4b. Wait for bot to be admitted (check status via API)
            logger.info("Waiting for bot to be admitted...")
            for _ in range(180):
                try:
                    bot_info = await self.recall.get_bot(self.bot_id)
                    status = bot_info.latest_status or ""
                    if "in_call" in status.lower():
                        self._admitted = True
                        logger.info("Bot admitted (status=%s)", status)
                        break
                except Exception:
                    pass
                await asyncio.sleep(1)

            # 4c. Start chat polling (fallback if webhook doesn't deliver)
            chat_poll_task = asyncio.create_task(self._poll_chat_messages())

            # 4d. Mute input, greet, then unmute after greeting plays
            self._speaking = True  # block audio input during greeting
            await asyncio.sleep(3)
            await self.pipeline.send_greeting()
            await asyncio.sleep(6)  # wait for greeting to finish playing
            self._speaking = False  # now start listening

            # 5. Wait until told to leave (or Ctrl+C)
            await self._leave_event.wait()

            # 6. Stop recording + farewell + leave
            logger.info("Leaving meeting ...")
            if self._recording and self.bot_id:
                try:
                    await self.recall.pause_recording(self.bot_id)
                    self._recording = False
                    logger.info("Recording stopped before leaving")
                except Exception:
                    pass

            try:
                await self.recall.send_chat_message(self.bot_id, "Stopping the recording and leaving. Goodbye!")
                await asyncio.sleep(2)
            except Exception:
                pass

            chat_poll_task.cancel()
            try:
                await self.recall.leave_call(self.bot_id)
            except Exception:
                pass
            server_task.cancel()

        except KeyboardInterrupt:
            logger.info("Interrupted by user")
        finally:
            if self.bot_id and not self._leaving:
                try:
                    await self.recall.leave_call(self.bot_id)
                except Exception:
                    pass
            await self.pipeline.close()

            # Download recording locally
            if self.bot_id:
                await self._download_recording()

            await self.recall.close()
            if tunnel:
                ngrok.disconnect(tunnel.public_url)
            logger.info("Agent stopped.")


async def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python -m meet_agent.agent <meet_url>")
        print("Example: python -m meet_agent.agent https://meet.google.com/abc-defg-hij")
        sys.exit(1)

    meet_url = sys.argv[1].strip()
    agent = MeetAgent(meet_url)
    await agent.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
