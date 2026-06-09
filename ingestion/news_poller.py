import asyncio
import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from config import settings
from ingestion.types import NewsItem
from store.redis_client import get_redis

DEDUP_TTL = 86400

RSS_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/?outputType=xml",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
    # OPP-2 expansion — verified RSS 2.0 (<channel><item>) feeds with stronger
    # institutional / DeFi coverage relevant to HYPE. Each feed degrades independently
    # (see _fetch_feed) so an outage on one never blocks the poll cycle.
    "https://www.theblock.co/rss.xml",
    "https://thedefiant.io/feed",
]


def _parse_rss(xml_text: str, currency: str) -> list[NewsItem]:
    items = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items
    channel = root.find("channel")
    if channel is None:
        return items
    for entry in channel.findall("item"):
        title_el = entry.find("title")
        link_el = entry.find("link")
        pub_el = entry.find("pubDate")
        guid_el = entry.find("guid")
        title = title_el.text if title_el is not None else ""
        link = link_el.text if link_el is not None else ""
        guid = guid_el.text if guid_el is not None else link
        if not title or not link:
            continue
        try:
            pub_dt = parsedate_to_datetime(pub_el.text) if pub_el is not None and pub_el.text else datetime.now(timezone.utc)
        except Exception:
            pub_dt = datetime.now(timezone.utc)
        items.append(NewsItem(
            id=hashlib.md5(guid.encode()).hexdigest(),
            title=title,
            url=link,
            published_at=pub_dt,
            currencies=[currency],
        ))
    return items


async def _fetch_feed(client: httpx.AsyncClient, url: str, currency: str) -> list[NewsItem]:
    try:
        resp = await client.get(url, timeout=10, follow_redirects=True)
        resp.raise_for_status()
        return _parse_rss(resp.text, currency)
    except Exception:
        return []


async def poll_news(symbol: str, queue: asyncio.Queue) -> None:
    redis = await get_redis()
    currency = symbol.replace("USDT", "").replace("BUSD", "")
    while True:
        try:
            async with httpx.AsyncClient() as client:
                results = await asyncio.gather(*[
                    _fetch_feed(client, url, currency)
                    for url in RSS_FEEDS
                ])
            for items in results:
                for item in items:
                    dedup_key = f"news:seen:{item.id}"
                    if not await redis.exists(dedup_key):
                        await redis.setex(dedup_key, DEDUP_TTL, "1")
                        await queue.put(item)
        except Exception:
            pass
        await asyncio.sleep(settings.news_poll_interval_seconds)
