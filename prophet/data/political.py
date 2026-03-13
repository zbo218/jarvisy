"""Political data sources: HouseStockWatcher (congressional trades) + Reddit sentiment."""

import os
import logging
from typing import Optional
from datetime import datetime, timedelta

import aiohttp

logger = logging.getLogger("prophet.data.political")

# HouseStockWatcher
HOUSE_STOCK_URL = "https://house-stock-watcher-data.s3-us-west-2.amazonaws.com/data/all_transactions.json"

# Reddit (via OAuth)
REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
REDDIT_API_URL = "https://oauth.reddit.com"


async def get_congressional_trades(days: int = 30) -> Optional[dict]:
    """Scrape recent congressional stock trades from HouseStockWatcher."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                HOUSE_STOCK_URL,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status != 200:
                    logger.warning(f"HouseStockWatcher returned {resp.status}")
                    return None
                data = await resp.json(content_type=None)

        cutoff = datetime.now() - timedelta(days=days)
        recent = []

        for trade in data:
            try:
                trade_date = datetime.strptime(trade.get("transaction_date", ""), "%Y-%m-%d")
                if trade_date >= cutoff:
                    recent.append({
                        "representative": trade.get("representative", ""),
                        "transaction_date": trade.get("transaction_date", ""),
                        "ticker": trade.get("ticker", ""),
                        "asset_description": trade.get("asset_description", ""),
                        "type": trade.get("type", ""),  # purchase or sale
                        "amount": trade.get("amount", ""),
                        "party": trade.get("party", ""),
                        "state": trade.get("state", ""),
                        "district": trade.get("district", ""),
                    })
            except (ValueError, TypeError):
                continue

        # Sort by date descending
        recent.sort(key=lambda x: x["transaction_date"], reverse=True)

        return {
            "source": "house_stock_watcher",
            "total_recent_trades": len(recent),
            "trades": recent[:50],  # Cap for context
        }
    except Exception as e:
        logger.error(f"HouseStockWatcher error: {e}")
        return None


async def _get_reddit_token() -> Optional[str]:
    """Get Reddit OAuth token."""
    client_id = os.getenv("REDDIT_CLIENT_ID")
    client_secret = os.getenv("REDDIT_CLIENT_SECRET")
    user_agent = os.getenv("REDDIT_USER_AGENT", "prophet-bot/1.0")

    if not client_id or not client_secret:
        logger.warning("Reddit credentials not configured")
        return None

    auth = aiohttp.BasicAuth(client_id, client_secret)
    data = {"grant_type": "client_credentials"}
    headers = {"User-Agent": user_agent}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                REDDIT_TOKEN_URL,
                auth=auth,
                data=data,
                headers=headers,
            ) as resp:
                if resp.status != 200:
                    return None
                result = await resp.json()
                return result.get("access_token")
    except Exception as e:
        logger.error(f"Reddit auth error: {e}")
        return None


async def get_reddit_sentiment(
    query: str,
    subreddits: list[str] = None,
    limit: int = 25,
) -> Optional[dict]:
    """Get Reddit posts and comments for sentiment analysis."""
    token = await _get_reddit_token()
    if not token:
        return None

    user_agent = os.getenv("REDDIT_USER_AGENT", "prophet-bot/1.0")
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": user_agent,
    }

    subreddits = subreddits or ["politics", "news", "worldnews", "economics"]

    try:
        all_posts = []
        async with aiohttp.ClientSession(headers=headers) as session:
            for sub in subreddits:
                url = f"{REDDIT_API_URL}/r/{sub}/search"
                params = {
                    "q": query,
                    "sort": "relevance",
                    "t": "week",
                    "limit": limit,
                    "restrict_sr": "true",
                }
                async with session.get(url, params=params) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()

                posts = data.get("data", {}).get("children", [])
                for post in posts:
                    pd = post.get("data", {})
                    all_posts.append({
                        "subreddit": sub,
                        "title": pd.get("title", ""),
                        "score": pd.get("score", 0),
                        "num_comments": pd.get("num_comments", 0),
                        "upvote_ratio": pd.get("upvote_ratio", 0),
                        "created_utc": pd.get("created_utc", 0),
                        "selftext": pd.get("selftext", "")[:300],
                    })

        all_posts.sort(key=lambda x: x["score"], reverse=True)

        return {
            "source": "reddit",
            "query": query,
            "total_posts": len(all_posts),
            "posts": all_posts[:30],
        }
    except Exception as e:
        logger.error(f"Reddit error: {e}")
        return None


async def get_political_data(topic: str) -> dict:
    """Aggregate political data from all sources."""
    import asyncio

    trades, sentiment = await asyncio.gather(
        get_congressional_trades(),
        get_reddit_sentiment(topic),
        return_exceptions=True,
    )

    result = {"congressional_trades": None, "reddit_sentiment": None}
    if isinstance(trades, dict):
        result["congressional_trades"] = trades
    if isinstance(sentiment, dict):
        result["reddit_sentiment"] = sentiment

    return result
