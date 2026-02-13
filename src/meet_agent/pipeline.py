"""OpenAI Realtime pipeline: audio in → audio + text out.

Uses OpenAI Realtime API (gpt-4o-realtime-preview) for voice conversation.
Streams raw PCM via WebSocket. Session stays alive indefinitely — no deafness,
no forced reconnects, full conversation context preserved.

Audio input:  PCM S16LE 16kHz mono (from Recall, resampled to 24kHz)
Audio output: PCM S16LE 24kHz mono (streamed chunk-by-chunk)
"""

from __future__ import annotations

import array
import asyncio
import base64
import json
import logging
from typing import Callable, Awaitable

import httpx
import websockets
from ddgs import DDGS

from .config import settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are Alex, a friendly and warm AI assistant in a Google Meet call.
- ALWAYS respond in ENGLISH.
- Keep responses concise (1-3 sentences). Be natural and conversational, like a helpful colleague.
- Be friendly and personable. If someone says "hi" or asks how you are, respond warmly and naturally.
- If asked to search — use the web_search tool. Links go to chat automatically. Say "Check the chat for links." NEVER read URLs aloud.
- RECORDING: This meeting is being recorded by default from the start. When someone says "stop recording" or "stop the recording", ONLY say "Recording stopped." and nothing else. Do NOT leave. Do NOT say goodbye. Just confirm recording stopped.
- LEAVING: Only leave when someone EXPLICITLY says "leave", "bye", "goodbye", or "you can leave". "Stop recording" is NEVER a leave command. These are COMPLETELY SEPARATE actions.
- Never mention transcripts.

RULES:
1. ALWAYS answer every question directed at you. Never ignore a question.
2. Your name is "Alex". When someone says "Alex" — you MUST respond immediately, no matter how long the silence has been. Even after 5, 10, or 30 minutes of silence — if someone says "Alex", respond right away.
3. After answering — STOP. No follow-up offers. No unsolicited filler.
4. If nobody is asking you anything — stay silent. But ALWAYS be ready to respond when called.
5. NEVER ask clarifying questions like "what should I search for?" — just do it.
"""

CHAT_SYSTEM_PROMPT = """\
Your name is Alex. You are an AI assistant in a Google Meet call.
Someone wrote you a message in the chat. Reply helpfully and concisely in ENGLISH.
If asked to search for something, use the information you have.
ALWAYS respond in ENGLISH.
Keep replies short — 2-3 sentences max.
"""

LEAVE_PHRASES = [
    "alex leave", "alex go", "alex you can leave", "alex please leave",
    "please leave the call", "please leave", "you can leave", "leave the call",
    "leave the code", "leave it", "live it", "leave the cool",
    "bye bye", "bye-bye", "goodbye alex", "bye alex",
    "you can go", "you should leave", "i said you leave", "i said leave",
    "could you leave", "can you leave", "you leave now",
    "go away", "get out", "disconnect", "hang up",
    "leave the meeting", "exit the call", "leave now",
    "алекс уйди", "алекс выйди", "алекс уходи",
    "уйди из звонка", "покинь звонок", "выйди из звонка",
    "уйди", "выйди", "отключись", "пока",
]


WEB_SEARCH_TOOL = {
    "type": "function",
    "name": "web_search",
    "description": "Search the internet for current information. Use this when someone asks you to find, look up, or search for something online.",
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query",
            },
        },
        "required": ["query"],
    },
}


def _do_web_search(query: str, max_results: int = 5) -> str:
    """Run a DuckDuckGo search and return formatted results."""
    try:
        ddgs = DDGS()
        results = list(ddgs.text(query, max_results=max_results))
        if not results:
            return "No results found."
        lines = []
        for i, r in enumerate(results, 1):
            title = r.get("title", "")
            url = r.get("href", "")
            if url:
                lines.append(f"{i}. {title}\n{url}")
            else:
                lines.append(f"{i}. {title}")
        output = "\n\n".join(lines)
        logger.info("Search formatted: %s", output[:300])
        return output
    except Exception as e:
        logger.exception("Search error")
        return f"Search failed: {e}"


def should_leave(text: str) -> bool:
    """Check if text contains a leave command."""
    lower = text.lower()
    return any(phrase in lower for phrase in LEAVE_PHRASES)


def _resample_16k_to_24k(pcm_16k: bytes) -> bytes:
    """Resample PCM S16LE from 16kHz to 24kHz via linear interpolation."""
    src = array.array("h")
    src.frombytes(pcm_16k)
    n = len(src)
    if n < 2:
        return pcm_16k

    out_len = (n * 3 + 1) // 2
    out = array.array("h", [0] * out_len)

    for i in range(out_len):
        pos = i * 2.0 / 3.0
        idx = int(pos)
        frac = pos - idx

        if idx + 1 < n:
            val = src[idx] * (1.0 - frac) + src[idx + 1] * frac
        else:
            val = src[min(idx, n - 1)]

        out[i] = max(-32768, min(32767, round(val)))

    return out.tobytes()


# Callback types
AudioChunkCallback = Callable[[bytes], Awaitable[None]]   # raw PCM chunk (streamed immediately)
TurnTextCallback = Callable[[str], Awaitable[None]]        # text on response complete (for chat)
TranscriptCallback = Callable[[str], Awaitable[None]]      # what participant said
InterruptCallback = Callable[[], Awaitable[None]]          # user interrupted bot's speech
SearchResultCallback = Callable[[str], Awaitable[None]]    # search results with URLs for chat


class OpenAIRealtimePipeline:
    """Streams audio to OpenAI Realtime API, receives voice + text responses.

    Audio input:  PCM S16LE 16kHz mono (resampled to 24kHz for OpenAI)
    Audio output: PCM S16LE 24kHz mono (streamed chunk-by-chunk)

    Session stays alive as long as WebSocket is open — no deafness bug,
    no reconnection needed, full conversation context preserved.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gpt-realtime-mini",
    ) -> None:
        self._api_key = api_key or settings.openai_api_key
        self._model = model
        self._ws = None
        self._listener_task: asyncio.Task | None = None
        self._reconnect_lock = asyncio.Lock()
        self._reconnecting = False

        # Callbacks
        self._audio_chunk_cb: AudioChunkCallback | None = None
        self._turn_text_cb: TurnTextCallback | None = None
        self._transcript_cb: TranscriptCallback | None = None
        self._interrupt_cb: InterruptCallback | None = None
        self._search_result_cb: SearchResultCallback | None = None

    @property
    def on_audio_chunk(self) -> AudioChunkCallback | None:
        return self._audio_chunk_cb

    @on_audio_chunk.setter
    def on_audio_chunk(self, cb: AudioChunkCallback | None) -> None:
        self._audio_chunk_cb = cb

    @property
    def on_turn_text(self) -> TurnTextCallback | None:
        return self._turn_text_cb

    @on_turn_text.setter
    def on_turn_text(self, cb: TurnTextCallback | None) -> None:
        self._turn_text_cb = cb

    @property
    def on_transcript(self) -> TranscriptCallback | None:
        return self._transcript_cb

    @on_transcript.setter
    def on_transcript(self, cb: TranscriptCallback | None) -> None:
        self._transcript_cb = cb

    @property
    def on_interrupted(self) -> InterruptCallback | None:
        return self._interrupt_cb

    @on_interrupted.setter
    def on_interrupted(self, cb: InterruptCallback | None) -> None:
        self._interrupt_cb = cb

    @property
    def on_search_result(self) -> SearchResultCallback | None:
        return self._search_result_cb

    @on_search_result.setter
    def on_search_result(self, cb: SearchResultCallback | None) -> None:
        self._search_result_cb = cb

    async def connect(self) -> None:
        """Open a persistent WebSocket connection to OpenAI Realtime API."""
        self._closed = False
        await self._do_connect()

    async def _do_connect(self) -> None:
        """Internal: establish WebSocket and configure session."""
        url = f"wss://api.openai.com/v1/realtime?model={self._model}"

        self._ws = await websockets.connect(
            url,
            additional_headers={
                "Authorization": f"Bearer {self._api_key}",
                "OpenAI-Beta": "realtime=v1",
            },
            ping_interval=20,
            ping_timeout=10,
        )
        logger.info("OpenAI Realtime connected (model=%s)", self._model)

        # Configure session
        await self._ws.send(json.dumps({
            "type": "session.update",
            "session": {
                "modalities": ["text", "audio"],
                "instructions": SYSTEM_PROMPT,
                "voice": "alloy",
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "input_audio_transcription": {
                    "model": "whisper-1",
                },
                "turn_detection": {
                    "type": "server_vad",
                    "threshold": 0.65,
                    "prefix_padding_ms": 200,
                    "silence_duration_ms": 300,
                },
                "tools": [WEB_SEARCH_TOOL],
            },
        }))
        logger.info("OpenAI session configured (VAD enabled, voice=alloy)")

        if self._listener_task:
            self._listener_task.cancel()
        self._listener_task = asyncio.create_task(self._listen())

    async def _reconnect(self) -> None:
        """Reconnect to OpenAI Realtime after a connection drop (with lock to prevent cascades).

        Retries indefinitely with exponential backoff (max 60s) until
        the connection is restored or the pipeline is explicitly closed.
        """
        if self._closed or self._reconnecting:
            return
        async with self._reconnect_lock:
            if self._closed or self._reconnecting:
                return
            self._reconnecting = True
            try:
                attempt = 0
                while not self._closed:
                    attempt += 1
                    try:
                        logger.info("OpenAI reconnecting (attempt %d) ...", attempt)
                        await self._do_connect()
                        logger.info("OpenAI reconnected successfully on attempt %d", attempt)
                        return
                    except Exception as e:
                        delay = min(attempt * 3, 60)
                        logger.warning(
                            "OpenAI reconnect attempt %d failed: %s — retrying in %ds",
                            attempt, e, delay,
                        )
                        await asyncio.sleep(delay)
            finally:
                self._reconnecting = False

    async def send_audio(self, pcm_bytes: bytes) -> None:
        """Forward a PCM audio chunk to OpenAI Realtime.

        Args:
            pcm_bytes: raw PCM S16LE 16kHz mono bytes from Recall
        """
        if not self._ws:
            return
        try:
            pcm_24k = _resample_16k_to_24k(pcm_bytes)
            b64 = base64.b64encode(pcm_24k).decode("ascii")
            await self._ws.send(json.dumps({
                "type": "input_audio_buffer.append",
                "audio": b64,
            }))
        except Exception:
            logger.warning("OpenAI send failed — triggering reconnect")
            asyncio.create_task(self._reconnect())

    async def send_greeting(self) -> None:
        """Make the bot greet first when joining the meeting."""
        if not self._ws:
            return
        try:
            await self._ws.send(json.dumps({
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "You just joined the meeting. FIRST warn that this meeting is being recorded, THEN greet. Example: 'Just a heads up, this meeting is being recorded. Hi everyone!' Keep it to ONE short sentence."}],
                },
            }))
            await self._ws.send(json.dumps({"type": "response.create"}))
            logger.info("Greeting triggered")
        except Exception as e:
            logger.warning("Failed to send greeting: %s", e)

    async def cancel_response(self) -> None:
        """Cancel the current response and clear input audio buffer."""
        if not self._ws:
            return
        try:
            await self._ws.send(json.dumps({"type": "response.cancel"}))
            await self._ws.send(json.dumps({"type": "input_audio_buffer.clear"}))
            logger.info("Response cancelled + input buffer cleared")
        except Exception:
            logger.warning("Failed to cancel response")

    async def cancel_input_audio(self) -> None:
        """Clear the input audio buffer to discard echo/stale audio."""
        if not self._ws:
            return
        try:
            await self._ws.send(json.dumps({"type": "input_audio_buffer.clear"}))
        except Exception:
            pass

    async def _listen(self) -> None:
        """Background task: receive events from OpenAI Realtime."""
        response_text_parts: list[str] = []
        total_audio_kb = 0

        try:
            async for raw_msg in self._ws:
                msg = json.loads(raw_msg)
                event_type = msg.get("type", "")

                # Audio chunk from model → stream immediately
                if event_type == "response.audio.delta":
                    audio_b64 = msg.get("delta", "")
                    if audio_b64 and self._audio_chunk_cb:
                        pcm = base64.b64decode(audio_b64)
                        total_audio_kb += len(pcm) // 1024
                        asyncio.create_task(self._audio_chunk_cb(pcm))

                # Model response transcript (accumulated)
                elif event_type == "response.audio_transcript.delta":
                    delta = msg.get("delta", "")
                    if delta:
                        response_text_parts.append(delta)

                # Function call complete → execute and return result
                elif event_type == "response.function_call_arguments.done":
                    fn_name = msg.get("name", "")
                    call_id = msg.get("call_id", "")
                    args_str = msg.get("arguments", "{}")
                    logger.info("Function call: %s(%s)", fn_name, args_str[:100])
                    asyncio.create_task(
                        self._handle_function_call(fn_name, call_id, args_str)
                    )

                # Response complete → send full text to chat
                elif event_type == "response.done":
                    text = "".join(response_text_parts).strip()
                    response_text_parts.clear()
                    if text:
                        logger.info("← OpenAI: %d KB audio, text: %s",
                                    total_audio_kb, text[:100])
                        total_audio_kb = 0
                        if self._turn_text_cb:
                            asyncio.create_task(self._turn_text_cb(text))

                # Input transcription (what participant said)
                elif event_type == "conversation.item.input_audio_transcription.completed":
                    transcript = msg.get("transcript", "").strip()
                    if transcript:
                        logger.info("Heard: %s", transcript)
                        if self._transcript_cb:
                            asyncio.create_task(self._transcript_cb(transcript))

                # User started speaking → interrupt bot's audio
                elif event_type == "input_audio_buffer.speech_started":
                    logger.info("Speech detected — interrupting bot audio")
                    if self._interrupt_cb:
                        asyncio.create_task(self._interrupt_cb())

                # User started speaking (used for logging only, not for interrupt)
                elif event_type == "input_audio_buffer.speech_started":
                    logger.debug("VAD: speech_started")

                # Error
                elif event_type == "error":
                    error = msg.get("error", {})
                    logger.error("OpenAI error: %s",
                                 error.get("message", str(error)))

                # Session events (debug)
                elif event_type in ("session.created", "session.updated"):
                    logger.debug("OpenAI %s", event_type)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.warning("OpenAI listener ended: %s", e)
            asyncio.create_task(self._reconnect())

    async def _handle_function_call(
        self, fn_name: str, call_id: str, args_str: str
    ) -> None:
        """Execute a function call and send the result back to OpenAI."""
        if not self._ws:
            return

        try:
            args = json.loads(args_str)
        except json.JSONDecodeError:
            args = {}

        if fn_name == "web_search":
            query = args.get("query", "")
            logger.info("Searching: %s", query)
            result = await asyncio.get_event_loop().run_in_executor(
                None, _do_web_search, query
            )
            logger.info("Search results: %s", result[:200])
            # Send search results with URLs to chat
            if self._search_result_cb and result:
                asyncio.create_task(self._search_result_cb(result))
        else:
            result = f"Unknown function: {fn_name}"

        try:
            # Send function result back
            await self._ws.send(json.dumps({
                "type": "conversation.item.create",
                "item": {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": result,
                },
            }))
            # Trigger a new response based on the result
            await self._ws.send(json.dumps({"type": "response.create"}))
        except Exception as e:
            logger.warning("Failed to send function result: %s", e)

    async def chat_reply(self, message: str) -> str:
        """Get a text-only reply via OpenAI Chat API (no voice)."""
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                    },
                    json={
                        "model": "gpt-4o-mini",
                        "messages": [
                            {"role": "system", "content": CHAT_SYSTEM_PROMPT},
                            {"role": "user", "content": message},
                        ],
                    },
                )
                data = resp.json()
                return data["choices"][0]["message"]["content"]
        except Exception as e:
            logger.error("Chat API error: %s", e)
            return "Sorry, I couldn't process that message."

    async def close(self) -> None:
        """Shut down the OpenAI Realtime session."""
        self._closed = True
        if self._listener_task:
            self._listener_task.cancel()
            try:
                await self._listener_task
            except (asyncio.CancelledError, Exception):
                pass
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
        self._ws = None
        logger.info("OpenAI Realtime disconnected")
