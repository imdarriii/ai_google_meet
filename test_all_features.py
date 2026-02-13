"""Automated test of ALL Recall AI features.

Tests:
  1. Join meeting
  2. Send chat message (greeting)
  3. Speak with voice (output_media) — bot talks in the meeting
  4. Send another chat message
  5. Speak farewell with voice
  6. Leave meeting
  7. Retrieve transcript

Usage:
    python test_all_features.py <meet_url>

Example:
    python test_all_features.py https://meet.google.com/shn-hkjo-yxd
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import sys
import time

from gtts import gTTS

from meet_agent.config import Settings
from meet_agent.transport.client import RecallClient
from meet_agent.transport.models import (
    AutomaticAudioOutput,
    AudioData,
    CreateBotRequest,
    InCallRecording,
    RecordingConfig,
    TranscriptConfig,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("test")


# ── Helper: text to base64 MP3 ────────────────────────────────


def text_to_b64_mp3(text: str, lang: str = "en") -> str:
    """Convert text to base64-encoded MP3 using Google TTS."""
    buf = io.BytesIO()
    tts = gTTS(text=text, lang=lang, slow=False)
    tts.write_to_fp(buf)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


# ── Test steps ─────────────────────────────────────────────────


def ok(msg: str) -> None:
    print(f"  [PASS] {msg}")


def fail(msg: str) -> None:
    print(f"  [FAIL] {msg}")


def step(n: int, msg: str) -> None:
    print()
    print(f"  --- Step {n}: {msg} ---")


async def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python test_all_features.py <meet_url>")
        print("Example: python test_all_features.py https://meet.google.com/shn-hkjo-yxd")
        return

    meet_url = sys.argv[1].strip()
    cfg = Settings()
    client = RecallClient(api_key=cfg.recall_api_key, base_url=cfg.recall_base_url)
    bot_id: str | None = None
    results: dict[str, bool] = {}

    print()
    print("=" * 55)
    print("  RECALL AI — FULL FEATURE TEST")
    print("=" * 55)
    print(f"  Region : {cfg.recall_region}")
    print(f"  Meet   : {meet_url}")
    print("=" * 55)

    # Pre-generate audio clips (takes a few seconds)
    print()
    print("  Generating voice clips...")

    msg_greeting = (
        "Hello everyone. I am the AI assistant bot. "
        "I have joined this meeting and started recording."
    )
    greeting_audio = text_to_b64_mp3(msg_greeting)
    print("  - Greeting ready")

    msg_test = "This is a test of my voice output. Can you hear me clearly?"
    test_audio = text_to_b64_mp3(msg_test)
    print("  - Test message ready")

    msg_confirm = (
        "If you can hear my voice and see messages in chat, "
        "all features are working correctly!"
    )
    confirm_audio = text_to_b64_mp3(msg_confirm)
    print("  - Confirm message ready")

    msg_farewell = (
        "Thank you everyone. I am now stopping the recording "
        "and leaving this meeting. Goodbye."
    )
    farewell_audio = text_to_b64_mp3(msg_farewell)
    print("  - Farewell ready")

    try:
        # ── STEP 1: Join ───────────────────────────────────────
        step(1, "JOIN MEETING")

        request = CreateBotRequest(
            meeting_url=meet_url,
            bot_name="AI Test Bot",
            automatic_audio_output=AutomaticAudioOutput(
                in_call_recording=InCallRecording(
                    data=AudioData(b64_data=greeting_audio),
                ),
            ),
            recording_config=RecordingConfig(transcript=TranscriptConfig()),
        )

        bot = await client.create_bot(request)
        bot_id = bot.id
        ok(f"Bot created: {bot.id}")

        print()
        print("  >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>")
        print("  >>>  Go to Meet and click ADMIT now!      >>>")
        print("  >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>")
        print()

        # Wait for bot to enter call
        print("  Waiting for admission", end="", flush=True)
        admitted = False
        for _ in range(45):  # max 90 seconds
            await asyncio.sleep(2)
            bot = await client.get_bot(bot_id)
            status = bot.latest_status

            if status and "in_call" in status:
                print()
                ok(f"Bot in call! Status: {status}")
                admitted = True
                results["1_join"] = True
                break
            elif bot.is_fatal:
                print()
                fail(f"FATAL: {bot.latest_message}")
                results["1_join"] = False
                return
            else:
                print(".", end="", flush=True)

        if not admitted:
            print()
            fail("Timeout — bot was not admitted")
            results["1_join"] = False
            return

        # Small delay to let recording stabilize
        await asyncio.sleep(2)

        # ── Helper: speak + chat simultaneously ─────────────────
        async def say(text: str, audio_b64: str, wait: int = 12) -> bool:
            """Send message as voice (output_audio) AND chat at the same time."""
            voice_ok = chat_ok = False
            try:
                await client.send_audio(bot_id, audio_b64)
                voice_ok = True
            except Exception as e:
                fail(f"Voice failed: {e}")
            try:
                await client.send_chat_message(bot_id, text)
                chat_ok = True
            except Exception as e:
                fail(f"Chat failed: {e}")
            # Wait for audio clip to finish playing before next one
            print(f"    (waiting {wait}s for audio to finish...)")
            await asyncio.sleep(wait)
            return voice_ok and chat_ok

        # ── STEP 2: Greeting (chat only — voice already auto-played) ─
        step(2, "GREETING (chat only — voice auto-played on join)")

        try:
            await client.send_chat_message(bot_id, msg_greeting)
            ok("Greeting chat sent (voice already playing from auto-output)")
            results["2_greeting"] = True
        except Exception as e:
            fail(f"Chat failed: {e}")
            results["2_greeting"] = False

        # Wait for auto-greeting audio to finish
        print("    (waiting 10s for auto-greeting to finish...)")
        await asyncio.sleep(10)

        # ── STEP 3: Test message (voice + chat) ───────────────
        step(3, "TEST MESSAGE (voice + chat)")

        if await say(msg_test, test_audio, wait=10):
            ok("Test message sent — voice + chat!")
            results["3_test"] = True
        else:
            results["3_test"] = False

        # ── STEP 4: Confirm message (voice + chat) ────────────
        step(4, "CONFIRM MESSAGE (voice + chat)")

        if await say(msg_confirm, confirm_audio, wait=12):
            ok("Confirm message sent — voice + chat!")
            results["4_confirm"] = True
        else:
            results["4_confirm"] = False

        # ── STEP 5: Status check ──────────────────────────────
        step(5, "STATUS HISTORY")

        bot = await client.get_bot(bot_id)
        for sc in bot.status_changes:
            t = str(sc.created_at)[:19] if sc.created_at else "?"
            print(f"    [{t}]  {sc.code}  {sc.sub_code or ''}")
        ok(f"Current status: {bot.latest_status}")
        results["5_status"] = True

        await asyncio.sleep(2)

        # ── STEP 6: Farewell (voice + chat) ───────────────────
        step(6, "FAREWELL (voice + chat)")

        if await say(msg_farewell, farewell_audio, wait=10):
            ok("Farewell sent — voice + chat!")
            results["6_farewell"] = True
        else:
            results["6_farewell"] = False

        # ── STEP 7: Leave ──────────────────────────────────────
        step(7, "LEAVE MEETING")

        try:
            await client.leave_call(bot_id)
            ok("Left the meeting")
            results["7_leave"] = True
            left_bot_id = bot_id
            bot_id = None  # don't leave again in finally
        except Exception as e:
            fail(f"Leave failed: {e}")
            results["7_leave"] = False
            left_bot_id = None

        await asyncio.sleep(5)

        # ── STEP 8: Retrieve transcript ────────────────────────
        step(8, "RETRIEVE TRANSCRIPT (post-call)")

        if left_bot_id:
            try:
                transcript = await client.get_transcript(left_bot_id)
                if transcript:
                    ok(f"Transcript retrieved! {len(transcript)} segments:")
                    for seg in transcript[:10]:  # show first 10
                        speaker = seg.get("speaker", "?")
                        words = " ".join(
                            w.get("text", "") for w in seg.get("words", [])
                        )
                        print(f"    [{speaker}] {words}")
                    results["8_transcript"] = True
                else:
                    ok("Transcript is empty (speak during the test to see data)")
                    results["8_transcript"] = True
            except Exception as e:
                fail(f"Transcript retrieval failed: {e}")
                results["8_transcript"] = False
        else:
            fail("No bot ID to retrieve transcript")
            results["8_transcript"] = False

    except KeyboardInterrupt:
        print("\n  Interrupted.")
    except Exception as e:
        print(f"\n  ERROR: {e}")
        import traceback
        traceback.print_exc()
    finally:
        if bot_id:
            print("\n  Cleaning up — leaving call...")
            try:
                await client.leave_call(bot_id)
            except Exception:
                pass
        await client.close()

    # ── FINAL REPORT ───────────────────────────────────────────
    print()
    print("=" * 55)
    print("  TEST RESULTS")
    print("=" * 55)
    for name, passed in results.items():
        status = "PASS" if passed else "FAIL"
        print(f"    [{status}]  {name}")
    total = len(results)
    passed = sum(1 for v in results.values() if v)
    print()
    print(f"  {passed}/{total} tests passed")
    print("=" * 55)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
