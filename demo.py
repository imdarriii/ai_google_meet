"""Interactive demo — test all working transport features.

Run:
    python demo.py

Then use the menu to control the bot inside Google Meet.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from meet_agent.config import Settings
from meet_agent.transport.client import RecallClient
from meet_agent.transport.models import (
    CreateBotRequest,
    RecordingConfig,
    TranscriptConfig,
)

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
)


def print_menu():
    print()
    print("=" * 50)
    print("  MEET AGENT — INTERACTIVE DEMO")
    print("=" * 50)
    print("  1  Send chat message")
    print("  2  Check bot status")
    print("  3  Show full status history")
    print("  4  Leave call & exit")
    print("  q  Force quit")
    print("=" * 50)


async def get_input(prompt: str) -> str:
    """Non-blocking input on Windows."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, lambda: input(prompt))


async def main() -> None:
    cfg = Settings()

    print()
    print("  Meet Agent Demo")
    print("  Region: %s" % cfg.recall_region)
    print()

    meet_url = await get_input("  Enter Google Meet URL: ")
    meet_url = meet_url.strip()
    if not meet_url.startswith("https://meet.google.com/"):
        print("  ERROR: Invalid Meet URL")
        return

    client = RecallClient(api_key=cfg.recall_api_key, base_url=cfg.recall_base_url)
    bot_id: str | None = None

    try:
        # ── JOIN ───────────────────────────────────────────────
        print()
        print("  Creating bot...")
        request = CreateBotRequest(
            meeting_url=meet_url,
            bot_name=cfg.bot_name,
            recording_config=RecordingConfig(transcript=TranscriptConfig()),
        )
        bot = await client.create_bot(request)
        bot_id = bot.id
        print("  Bot created: %s" % bot.id)
        print()
        print("  >>> Go to Google Meet and click ADMIT <<<")
        print()

        # ── Wait for bot to enter the call ─────────────────────
        print("  Waiting for bot to join...", end="", flush=True)
        for _ in range(60):  # max 2 min wait
            await asyncio.sleep(2)
            bot = await client.get_bot(bot_id)
            status = bot.latest_status

            if status == "in_call_recording":
                print()
                print("  BOT IS IN THE CALL AND RECORDING!")
                break
            elif status == "fatal":
                print()
                print("  FATAL: %s" % bot.latest_message)
                return
            elif status and "in_call" in status:
                print()
                print("  Bot in call: %s" % status)
                break
            else:
                print(".", end="", flush=True)
        else:
            print()
            print("  Timeout waiting for admission.")
            return

        # ── Send greeting chat message ─────────────────────────
        print()
        print("  Sending greeting to chat...")
        try:
            await client.send_chat_message(
                bot_id,
                "Hello everyone! I'm AI Test Bot. I have joined and started recording this meeting."
            )
            print("  Chat message sent! Check the Meet chat panel.")
        except Exception as e:
            print("  Chat send failed: %s" % e)

        # ── Interactive menu loop ──────────────────────────────
        while True:
            print_menu()
            choice = await get_input("  > ")
            choice = choice.strip()

            if choice == "1":
                msg = await get_input("  Type message: ")
                msg = msg.strip()
                if msg:
                    try:
                        await client.send_chat_message(bot_id, msg)
                        print("  Sent!")
                    except Exception as e:
                        print("  Error: %s" % e)

            elif choice == "2":
                bot = await client.get_bot(bot_id)
                print("  Status: %s" % bot.latest_status)
                if bot.latest_message:
                    print("  Message: %s" % bot.latest_message)

            elif choice == "3":
                bot = await client.get_bot(bot_id)
                print()
                for sc in bot.status_changes:
                    t = str(sc.created_at)[:19] if sc.created_at else "?"
                    print("  [%s]  %s  %s" % (
                        t,
                        sc.code,
                        ("(%s)" % sc.sub_code) if sc.sub_code else "",
                    ))
                print()

            elif choice == "4":
                print()
                print("  Sending farewell chat...")
                try:
                    await client.send_chat_message(
                        bot_id,
                        "Recording stopped. Thank you everyone! Goodbye."
                    )
                except Exception:
                    pass
                await asyncio.sleep(1)
                print("  Leaving call...")
                try:
                    await client.leave_call(bot_id)
                    print("  Left successfully!")
                except Exception as e:
                    print("  Leave error: %s" % e)
                bot_id = None  # don't leave again in finally
                break

            elif choice.lower() == "q":
                break

            else:
                print("  Unknown option")

    except KeyboardInterrupt:
        print("\n  Interrupted.")
    except Exception as e:
        print("  Error: %s" % e)
    finally:
        if bot_id:
            print("  Cleaning up — leaving call...")
            try:
                await client.leave_call(bot_id)
            except Exception:
                pass
        await client.close()
        print("  Done.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
