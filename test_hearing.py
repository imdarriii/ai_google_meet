"""Minimal test: does the bot HEAR you?

Joins Meet, starts webhook, prints every transcript that arrives.
No AI, no responses — just listening.

Usage:
    python test_hearing.py <meet_url>
"""

import asyncio
import sys
import logging

import uvicorn
from pyngrok import ngrok

from meet_agent.config import Settings
from meet_agent.transport.client import RecallClient
from meet_agent.transport.models import (
    CreateBotRequest,
    RealTimeEndpoint,
    RealTimeEndpointType,
    RecordingConfig,
    TranscriptConfig,
)

from fastapi import FastAPI, Request, Response

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("hearing")

app = FastAPI()


@app.post("/webhook/transcription")
async def on_transcript(request: Request):
    body = await request.json()
    log.info("=== TRANSCRIPT ===")
    log.info("%s", body)

    # Try to extract readable text
    try:
        data = body.get("data", body)
        if isinstance(data, dict):
            words = data.get("data", {}).get("words", [])
            speaker = data.get("data", {}).get("participant", {}).get("name", "?")
            text = " ".join(w.get("text", "") for w in words)
            if text:
                log.info(">>> [%s] said: %s", speaker, text)
    except Exception as e:
        log.info("(could not parse: %s)", e)

    return Response(status_code=200)


@app.post("/webhook/bot-status")
async def on_status(request: Request):
    body = await request.json()
    log.info("=== STATUS === %s", body)
    return Response(status_code=200)


@app.post("/{path:path}")
async def catch_all(request: Request, path: str):
    body = await request.json()
    log.info("=== OTHER POST /%s === %s", path, body)
    return Response(status_code=200)


@app.get("/health")
async def health():
    return {"status": "ok"}


async def main():
    if len(sys.argv) < 2:
        print("Usage: python test_hearing.py <meet_url>")
        return

    meet_url = sys.argv[1].strip()
    cfg = Settings()
    client = RecallClient(api_key=cfg.recall_api_key, base_url=cfg.recall_base_url)

    # 1. Start ngrok
    log.info("Starting ngrok on port %d...", cfg.webhook_port)
    tunnel = ngrok.connect(cfg.webhook_port, "http")
    public_url = tunnel.public_url.replace("http://", "https://")
    log.info("ngrok: %s", public_url)

    # 2. Start webhook server
    server = uvicorn.Server(uvicorn.Config(
        app, host="0.0.0.0", port=cfg.webhook_port, log_level="warning",
    ))
    server_task = asyncio.create_task(server.serve())
    await asyncio.sleep(1)

    # 3. Test that webhook is reachable
    import httpx
    async with httpx.AsyncClient() as http:
        try:
            r = await http.get(f"{public_url}/health")
            log.info("Webhook health check: %s", r.json())
        except Exception as e:
            log.error("Webhook NOT reachable: %s", e)
            return

    # 4. Create bot
    log.info("Creating bot for %s ...", meet_url)
    request = CreateBotRequest(
        meeting_url=meet_url,
        bot_name="Hearing Test Bot",
        recording_config=RecordingConfig(
            transcript=TranscriptConfig(),
            realtime_endpoints=[
                RealTimeEndpoint(
                    type=RealTimeEndpointType.WEBHOOK,
                    url=f"{public_url}/webhook/transcription",
                    events=["transcript.data"],
                ),
            ],
        ),
    )
    bot = await client.create_bot(request)
    log.info("Bot created: %s", bot.id)

    print()
    print("=" * 50)
    print("  HEARING TEST")
    print("  1. Go to Meet and ADMIT the bot")
    print("  2. Say something out loud")
    print("  3. Watch this terminal for your words")
    print("  Press Ctrl+C to stop")
    print("=" * 50)
    print()

    try:
        await asyncio.Event().wait()  # run forever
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
