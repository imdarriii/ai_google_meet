"""Verify that RECALL_API_KEY and GOOGLE_API_KEY are valid."""

import asyncio
import sys

import httpx
from meet_agent.config import settings


async def check_recall() -> bool:
    """List bots — 200 means the key works."""
    print(f"  Region:   {settings.recall_region}")
    print(f"  Base URL: {settings.recall_base_url}")
    key = settings.recall_api_key
    if not key:
        print("  RECALL_API_KEY is empty in .env")
        return False
    print(f"  Key:      {key[:8]}...{key[-4:]}")

    async with httpx.AsyncClient(
        base_url=settings.recall_base_url,
        headers={"Authorization": f"Token {key}"},
        timeout=15,
    ) as client:
        resp = await client.get("/api/v1/bot/")
        print(f"  GET /api/v1/bot/ -> {resp.status_code}")
        if resp.status_code == 200:
            bots = resp.json().get("results", [])
            print(f"  Bots on account: {len(bots)}")
            return True
        print(f"  Response: {resp.text[:200]}")
        return False


async def check_google() -> bool:
    """Call Gemini models.list — 200 means the key works."""
    key = settings.google_api_key
    if not key:
        print("  GOOGLE_API_KEY is empty in .env")
        return False
    print(f"  Key: {key[:8]}...{key[-4:]}")

    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": key},
        )
        print(f"  GET /v1beta/models -> {resp.status_code}")
        if resp.status_code == 200:
            models = resp.json().get("models", [])
            gemini_live = [
                m["name"] for m in models
                if "gemini" in m.get("name", "").lower()
            ]
            print(f"  Gemini models available: {len(gemini_live)}")
            if gemini_live:
                print(f"  Examples: {', '.join(gemini_live[:5])}")
            return True
        print(f"  Response: {resp.text[:300]}")
        return False


async def main() -> None:
    results: dict[str, bool] = {}

    print("\n1) Recall AI API key")
    print("-" * 40)
    try:
        results["Recall AI"] = await check_recall()
    except Exception as exc:
        print(f"  ERROR: {exc}")
        results["Recall AI"] = False

    print("\n2) Google Gemini API key")
    print("-" * 40)
    try:
        results["Google Gemini"] = await check_google()
    except Exception as exc:
        print(f"  ERROR: {exc}")
        results["Google Gemini"] = False

    print("\n" + "=" * 40)
    print("RESULTS")
    print("=" * 40)
    all_ok = True
    for name, ok in results.items():
        status = "OK" if ok else "FAIL"
        print(f"  {name}: {status}")
        if not ok:
            all_ok = False

    if not all_ok:
        print("\nFix missing/invalid keys in .env and re-run.")
        sys.exit(1)
    else:
        print("\nAll keys valid! Ready to build the pipeline.")


if __name__ == "__main__":
    asyncio.run(main())
