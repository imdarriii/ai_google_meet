"""Test what Recall API accepts for real-time transcription."""

import asyncio
import httpx
from meet_agent.config import Settings

async def main():
    cfg = Settings()
    url = f"{cfg.recall_base_url}/api/v1/bot/"
    headers = {"Authorization": f"Token {cfg.recall_api_key}"}

    # Try with real_time_transcription field
    payload = {
        "meeting_url": "https://meet.google.com/fem-meek-rre",
        "bot_name": "Test",
        "real_time_transcription": {
            "destination_url": "https://example.com/webhook",
            "partial_results": True,
        },
    }

    async with httpx.AsyncClient(timeout=15) as client:
        print("Attempt 1: real_time_transcription at top level")
        r = await client.post(url, json=payload, headers=headers)
        print(f"  Status: {r.status_code}")
        print(f"  Body: {r.text[:500]}")

        if r.status_code != 201:
            # Try without it — just recording_config with real_time_endpoints
            payload2 = {
                "meeting_url": "https://meet.google.com/fem-meek-rre",
                "bot_name": "Test",
                "recording_config": {
                    "transcript": {"provider": {"meeting_captions": {}}},
                    "real_time_endpoints": [
                        {
                            "type": "webhook",
                            "config": {
                                "url": "https://example.com/webhook",
                                "events": ["transcript.data"],
                            },
                        },
                    ],
                },
            }
            print("\nAttempt 2: recording_config.real_time_endpoints")
            r2 = await client.post(url, json=payload2, headers=headers)
            print(f"  Status: {r2.status_code}")
            print(f"  Body: {r2.text[:500]}")

            # Try with just transcript_destination_url
            payload3 = {
                "meeting_url": "https://meet.google.com/fem-meek-rre",
                "bot_name": "Test",
                "transcription_options": {
                    "provider": "meeting_captions",
                },
                "real_time_transcription": {
                    "destination_url": "https://example.com/webhook",
                    "partial_results": True,
                },
            }
            print("\nAttempt 3: transcription_options + real_time_transcription")
            r3 = await client.post(url, json=payload3, headers=headers)
            print(f"  Status: {r3.status_code}")
            print(f"  Body: {r3.text[:500]}")

asyncio.run(main())
