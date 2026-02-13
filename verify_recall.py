"""Smoke test — verify Recall AI transport layer with a live Google Meet call.

Usage:
    python verify_recall.py
"""

from __future__ import annotations

import asyncio
import logging

from meet_agent.config import Settings
from meet_agent.transport.client import RecallClient
from meet_agent.transport.models import (
    CreateBotRequest,
    RecordingConfig,
    TranscriptConfig,
)

MEET_URL = "https://meet.google.com/shn-hkjo-yxd"
BOT_NAME = "AI Test Bot"
STAY_DURATION = 5 * 60  # seconds

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("smoke")


async def main() -> None:
    cfg = Settings()
    log.info("Region   : %s", cfg.recall_region)
    log.info("Base URL : %s", cfg.recall_base_url)
    log.info("API Key  : %s...%s", cfg.recall_api_key[:6], cfg.recall_api_key[-4:])
    log.info("Meet URL : %s", MEET_URL)
    log.info("Bot Name : %s", BOT_NAME)
    print("=" * 60)

    client = RecallClient(api_key=cfg.recall_api_key, base_url=cfg.recall_base_url)
    bot_id: str | None = None

    try:
        # ── 1. Create bot ──────────────────────────────────────
        log.info("Creating bot...")
        request = CreateBotRequest(
            meeting_url=MEET_URL,
            bot_name=BOT_NAME,
            recording_config=RecordingConfig(transcript=TranscriptConfig()),
        )

        bot = await client.create_bot(request)
        bot_id = bot.id
        log.info("Bot created!  id=%s", bot.id)
        log.info("Initial status: %s", bot.latest_status)

        if bot.is_fatal:
            log.error("FATAL on create: %s", bot.latest_message)
            return

        print()
        print(">>> Open Google Meet and click 'Admit' when you see the bot <<<")
        print()

        # ── 2. Poll status ─────────────────────────────────────
        prev_status = bot.latest_status
        elapsed = 0
        poll_interval = 4

        while elapsed < STAY_DURATION:
            await asyncio.sleep(poll_interval)
            elapsed += poll_interval

            try:
                bot = await client.get_bot(bot_id)
            except Exception as exc:
                log.warning("Poll error: %s", exc)
                continue

            current = bot.latest_status

            if current != prev_status:
                log.info("STATUS: %s --> %s", prev_status, current)
                if bot.latest_message:
                    log.info("  message: %s", bot.latest_message)

                # Print full status history
                for sc in bot.status_changes:
                    log.info(
                        "  [%s] %s (sub=%s)",
                        sc.created_at or "?",
                        sc.code,
                        sc.sub_code or "-",
                    )

                prev_status = current

                if bot.is_done:
                    log.info("Bot reached terminal state: %s", current)
                    break
            else:
                m, s = divmod(elapsed, 60)
                print(f"  [{m:02d}:{s:02d}] status={current}", end="\r", flush=True)

        print()
        log.info("Polling finished after %d seconds", elapsed)

    except KeyboardInterrupt:
        log.info("Ctrl+C — stopping...")
    except Exception:
        log.exception("Unexpected error")
    finally:
        if bot_id:
            log.info("Leaving call (bot=%s)...", bot_id)
            try:
                await client.leave_call(bot_id)
                log.info("Leave sent OK")
            except Exception as exc:
                log.warning("Leave error: %s", exc)

        await client.close()
        log.info("Done.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
