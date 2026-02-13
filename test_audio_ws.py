"""Test: does Recall send raw audio via WebSocket?

Creates a WS server, configures Recall bot to stream audio to it,
prints stats on received audio chunks.

Usage:
    python test_audio_ws.py <meet_url>
"""

import asyncio
import sys
import logging
import time

import uvicorn
from pyngrok import ngrok
from fastapi import FastAPI, WebSocket, Request, Response

from meet_agent.config import Settings
from meet_agent.transport.client import RecallClient
from meet_agent.transport.models import (
    CreateBotRequest,
    RealTimeEndpoint,
    RealTimeEndpointType,
    RecordingConfig,
    TranscriptConfig,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("audio_ws")

app = FastAPI()

# Stats
chunks_received = 0
bytes_received = 0
start_time = None


@app.websocket("/ws/audio")
async def audio_ws(websocket: WebSocket):
    global chunks_received, bytes_received, start_time
    await websocket.accept()
    log.info(">>> RECALL CONNECTED to our WebSocket!")
    start_time = time.time()

    try:
        while True:
            data = await websocket.receive()

            if "bytes" in data and data["bytes"]:
                chunk = data["bytes"]
                chunks_received += 1
                bytes_received += len(chunk)

                if chunks_received % 50 == 1:
                    elapsed = time.time() - start_time
                    log.info(
                        "Audio: %d chunks, %d KB, %.1f sec",
                        chunks_received,
                        bytes_received // 1024,
                        elapsed,
                    )

            elif "text" in data and data["text"]:
                log.info("WS text message: %s", data["text"][:200])

    except Exception as e:
        log.info("WebSocket closed: %s", e)
    finally:
        elapsed = time.time() - (start_time or time.time())
        log.info(
            "TOTAL: %d chunks, %d KB in %.1f sec",
            chunks_received,
            bytes_received // 1024,
            elapsed,
        )


@app.get("/health")
async def health():
    return {"status": "ok"}


async def main():
    if len(sys.argv) < 2:
        print("Usage: python test_audio_ws.py <meet_url>")
        return

    meet_url = sys.argv[1].strip()
    cfg = Settings()
    client = RecallClient(api_key=cfg.recall_api_key, base_url=cfg.recall_base_url)

    # 1. Start ngrok
    log.info("Starting ngrok on port %d...", cfg.webhook_port)
    tunnel = ngrok.connect(cfg.webhook_port, "http")
    public_url = tunnel.public_url.replace("http://", "https://")
    ws_url = public_url.replace("https://", "wss://")
    log.info("ngrok: %s", public_url)
    log.info("WS URL: %s/ws/audio", ws_url)

    # 2. Start server
    server = uvicorn.Server(uvicorn.Config(
        app, host="0.0.0.0", port=cfg.webhook_port, log_level="warning",
    ))
    server_task = asyncio.create_task(server.serve())
    await asyncio.sleep(1)

    # 3. Create bot with audio WebSocket
    log.info("Creating bot for %s ...", meet_url)
    # Build request with raw JSON to include audio_mixed_raw
    import httpx as hx
    raw_payload = {
        "meeting_url": meet_url,
        "bot_name": "Audio WS Test",
        "recording_config": {
            "transcript": {"provider": {"meeting_captions": {}}},
            "audio_mixed_raw": {},
            "realtime_endpoints": [
                {
                    "type": "websocket",
                    "url": f"{ws_url}/ws/audio",
                    "events": ["audio_mixed_raw.data"],
                },
            ],
        },
    }
    async with hx.AsyncClient(
        base_url=cfg.recall_base_url,
        headers={"Authorization": f"Token {cfg.recall_api_key}"},
        timeout=15,
    ) as http:
        resp = await http.post("/api/v1/bot/", json=raw_payload)
        resp.raise_for_status()
        bot_data = resp.json()

    class FakeBot:
        def __init__(self, d):
            self.id = d["id"]
    bot = FakeBot(bot_data)
    log.info("Bot created: %s", bot.id)

    print()
    print("=" * 50)
    print("  AUDIO WEBSOCKET TEST")
    print("  1. Go to Meet and ADMIT the bot")
    print("  2. Speak — watch for audio chunks here")
    print("  Press Ctrl+C to stop")
    print("=" * 50)
    print()

    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        log.info("Leaving call...")
        try:
            await client.leave_call(bot.id)
        except Exception:
            pass
        await client.close()
        ngrok.disconnect(tunnel.public_url)
        server_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
