import asyncio
from dataclasses import dataclass

from config import settings
from engines.types import SentimentSignal
from ingestion.types import NewsItem
from llm.client import complete

HIGH_RISK_THRESHOLD = -0.7
NORMAL_THRESHOLD = -0.3
MAX_NEWS_ITEMS = 20


@dataclass
class _LLMScore:
    score: float      # -1.0 to 1.0
    relevance: float  # 0.0 to 1.0


async def _score_item(item: NewsItem) -> _LLMScore:
    prompt = (
        f"Score this crypto news headline.\n"
        f"Headline: {item.title}\n"
        f"score: float -1.0 (very bearish) to 1.0 (very bullish)\n"
        f"relevance: float 0.0 (irrelevant) to 1.0 (highly relevant to price)"
    )
    return await complete(
        prompt, _LLMScore,
        model=settings.sentiment_llm_model or None,
    )


async def compute_sentiment_signal(news: list[NewsItem], macro_flag: str) -> SentimentSignal:
    if not news:
        return SentimentSignal(score=0.0, item_count=0)
    if macro_flag == "HIGH_RISK":
        return SentimentSignal(score=0.0, item_count=len(news))

    items = news[:MAX_NEWS_ITEMS]
    raw = await asyncio.gather(*[_score_item(i) for i in items], return_exceptions=True)
    scores = [s for s in raw if isinstance(s, _LLMScore)]
    if not scores:
        return SentimentSignal(score=0.0, item_count=len(items))
    total_weight = sum(s.relevance for s in scores)
    if total_weight == 0:
        return SentimentSignal(score=0.0, item_count=len(items))
    weighted = sum(s.score * s.relevance for s in scores) / total_weight
    return SentimentSignal(score=weighted, item_count=len(items))


def update_macro_flag(current_flag: str, sentiment_score: float) -> str:
    if sentiment_score < HIGH_RISK_THRESHOLD:
        return "HIGH_RISK"
    if sentiment_score > NORMAL_THRESHOLD:
        return "NORMAL"
    return current_flag
