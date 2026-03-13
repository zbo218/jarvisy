"""News data sources: NewsAPI + Brave Search."""

import os
import logging
from typing import Optional

import aiohttp

logger = logging.getLogger("prophet.data.news")

NEWSAPI_URL = "https://newsapi.org/v2/everything"
BRAVE_URL = "https://api.search.brave.com/res/v1/news/search"


async def get_news_articles(
    query: str,
    days: int = 7,
    limit: int = 20,
) -> Optional[dict]:
    """Search news articles via NewsAPI."""
    api_key = os.getenv("NEWSAPI_KEY")
    if not api_key:
        logger.warning("NEWSAPI_KEY not set")
        return None

    from datetime import datetime, timedelta
    from_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

    params = {
        "q": query,
        "from": from_date,
        "sortBy": "relevancy",
        "pageSize": limit,
        "language": "en",
        "apiKey": api_key,
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(NEWSAPI_URL, params=params) as resp:
                if resp.status != 200:
                    logger.warning(f"NewsAPI returned {resp.status}")
                    return None
                data = await resp.json()

        articles = data.get("articles", [])
        return {
            "source": "newsapi",
            "query": query,
            "total_results": data.get("totalResults", 0),
            "articles": [
                {
                    "title": a.get("title", ""),
                    "source": a.get("source", {}).get("name", ""),
                    "published_at": a.get("publishedAt", ""),
                    "description": a.get("description", ""),
                    "content": (a.get("content") or "")[:500],
                }
                for a in articles
            ],
        }
    except Exception as e:
        logger.error(f"NewsAPI error: {e}")
        return None


async def brave_search(query: str, count: int = 10) -> Optional[dict]:
    """Search news via Brave Search API."""
    api_key = os.getenv("BRAVE_API_KEY")
    if not api_key:
        logger.warning("BRAVE_API_KEY not set")
        return None

    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "X-Subscription-Token": api_key,
    }
    params = {"q": query, "count": count, "freshness": "pw"}  # past week

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                BRAVE_URL,
                headers=headers,
                params=params,
            ) as resp:
                if resp.status != 200:
                    logger.warning(f"Brave Search returned {resp.status}")
                    return None
                data = await resp.json()

        results = data.get("results", [])
        return {
            "source": "brave_search",
            "query": query,
            "results": [
                {
                    "title": r.get("title", ""),
                    "url": r.get("url", ""),
                    "description": r.get("description", ""),
                    "age": r.get("age", ""),
                }
                for r in results
            ],
        }
    except Exception as e:
        logger.error(f"Brave Search error: {e}")
        return None


async def get_news_data(topic: str) -> dict:
    """Aggregate news from all sources."""
    import asyncio

    newsapi, brave = await asyncio.gather(
        get_news_articles(topic),
        brave_search(topic),
        return_exceptions=True,
    )

    result = {"newsapi": None, "brave_search": None}
    if isinstance(newsapi, dict):
        result["newsapi"] = newsapi
    if isinstance(brave, dict):
        result["brave_search"] = brave

    return result
