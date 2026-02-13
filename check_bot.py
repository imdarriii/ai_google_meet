import asyncio
from meet_agent.config import Settings
from meet_agent.transport.client import RecallClient

async def check():
    cfg = Settings()
    c = RecallClient(api_key=cfg.recall_api_key, base_url=cfg.recall_base_url)
    bot = await c.get_bot("d92ab232-8842-4707-825e-6a8d8ca447ba")
    for sc in bot.status_changes:
        t = str(sc.created_at)[:19] if sc.created_at else "?"
        sub = sc.sub_code or ""
        msg = sc.message or ""
        print(f"  [{t}] {sc.code} {sub} {msg}")
    print(f"\nCurrent status: {bot.latest_status}")
    await c.close()

asyncio.run(check())
