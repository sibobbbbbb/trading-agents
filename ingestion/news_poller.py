import asyncio
import json
from datetime import datetime, timezone

import httpx

from config import settings
from ingestion.types import NewsItem
from store.redis_client import get_redis

CRYPTOPANIC_URL = "https://cryptopanic.com/api/v1/posts/"
DEDUP_TTL = 86400


async def _fetch_news(symbol: str) -> list[NewsItem]:
    currency = symbol.replace("USDT", "").replace("BUSD", "")
    params = {"auth_token": settings.cryptopanic_api_key, "currencies": currency, "kind": "news"}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(CRYPTOPANIC_URL, params=params)
        resp.raise_for_status()
    items = []
    for post in resp.json().get("results", []):
        currencies = [c["code"] for c in post.get("currencies", [])]
        items.append(NewsItem(
            id=str(post["id"]),
            title=post["title"],
            url=post["url"],
            published_at=datetime.fromisoformat(post["published_at"].replace("Z", "+00:00")),
            currencies=currencies,
        ))
    return items


async def poll_news(symbol: str, queue: asyncio.Queue) -> None:
    redis = await get_redis()
    while True:
        try:
            items = await _fetch_news(symbol)
            for item in items:
                dedup_key = f"news:seen:{item.id}"
                if not await redis.exists(dedup_key):
                    await redis.setex(dedup_key, DEDUP_TTL, "1")
                    await queue.put(item)
        except Exception:
            pass  # transient errors are non-fatal
        await asyncio.sleep(settings.news_poll_interval_seconds)
