"""Test what format Recall expects for WebSocket audio endpoint."""

import asyncio
import httpx
from meet_agent.config import Settings

async def main():
    cfg = Settings()
    url = f"{cfg.recall_base_url}/api/v1/bot/"
    headers = {"Authorization": f"Token {cfg.recall_api_key}"}

    tests = [
        ("audio_mixed_raw.data", {
            "meeting_url": "https://meet.google.com/fem-meek-rre",
            "bot_name": "Test WS",
            "recording_config": {
                "transcript": {"provider": {"meeting_captions": {}}},
                "realtime_endpoints": [
                    {
                        "type": "websocket",
                        "url": "wss://example.com/ws/audio",
                        "events": ["audio_mixed_raw.data"],
                    },
                ],
            },
        }),
        ("audio_separate_raw.data", {
            "meeting_url": "https://meet.google.com/fem-meek-rre",
            "bot_name": "Test WS2",
            "recording_config": {
                "transcript": {"provider": {"meeting_captions": {}}},
                "realtime_endpoints": [
                    {
                        "type": "websocket",
                        "url": "wss://example.com/ws/audio",
                        "events": ["audio_separate_raw.data"],
                    },
                ],
            },
        }),
        ("audio_mixed_raw.data + audio_mixed_raw config", {
            "meeting_url": "https://meet.google.com/fem-meek-rre",
            "bot_name": "Test WS3",
            "recording_config": {
                "transcript": {"provider": {"meeting_captions": {}}},
                "audio_mixed_raw": {},
                "realtime_endpoints": [
                    {
                        "type": "websocket",
                        "url": "wss://example.com/ws/audio",
                        "events": ["audio_mixed_raw.data"],
                    },
                ],
            },
        }),
    ]

    async with httpx.AsyncClient(timeout=15) as client:
        for name, payload in tests:
            r = await client.post(url, json=payload, headers=headers)
            print(f"\n--- {name} ---")
            print(f"  Status: {r.status_code}")
            if r.status_code != 201:
                print(f"  Error: {r.text[:400]}")
            else:
                bot_id = r.json()["id"]
                print(f"  OK! Bot: {bot_id}")
                await client.post(f"{cfg.recall_base_url}/api/v1/bot/{bot_id}/leave_call/", headers=headers)

asyncio.run(main())
