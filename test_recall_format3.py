"""Test correct realtime_endpoints format."""

import asyncio
import json
import httpx
from meet_agent.config import Settings

async def main():
    cfg = Settings()
    url = f"{cfg.recall_base_url}/api/v1/bot/"
    headers = {"Authorization": f"Token {cfg.recall_api_key}"}

    payload = {
        "meeting_url": "https://meet.google.com/fem-meek-rre",
        "bot_name": "Test RT3",
        "recording_config": {
            "transcript": {"provider": {"meeting_captions": {}}},
            "realtime_endpoints": [
                {
                    "type": "webhook",
                    "url": "https://example.com/webhook/transcription",
                    "events": ["transcript.data"],
                },
            ],
        },
    }

    async with httpx.AsyncClient(timeout=15) as client:
        print("Test: {type, url, events} flat")
        r = await client.post(url, json=payload, headers=headers)
        print(f"  Status: {r.status_code}")
        body = r.json()
        endpoints = body.get("recording_config", {}).get("realtime_endpoints", "NOT FOUND")
        print(f"  realtime_endpoints: {json.dumps(endpoints, indent=2)}")

        if r.status_code == 201:
            bot_id = body["id"]
            print(f"  SUCCESS! Bot: {bot_id}")
            await client.post(f"{cfg.recall_base_url}/api/v1/bot/{bot_id}/leave_call/", headers=headers)

asyncio.run(main())
