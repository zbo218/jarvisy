"""Step 1: Market Scanner - Scans Kalshi markets every 15 minutes."""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from prophet.kalshi_client import KalshiClient
from prophet.db import execute, execute_insert

logger = logging.getLogger("prophet.scanner")

# Filter criteria
MIN_LIQUIDITY = 1000  # $10 in cents
MIN_DAYS_TO_CLOSE = 1
MAX_DAYS_TO_CLOSE = 30
MIN_SPREAD_FLAG = 0.08  # 8 cent spread flags as unusual
MIN_PRICE_MOVE = 0.10  # 10% price move flags as unusual
MAX_SHORTLIST = 20


def _classify_market(title: str, category: str = "") -> str:
    """Classify market into a topic category for research routing."""
    title_lower = (title + " " + (category or "")).lower()

    weather_terms = ["temperature", "weather", "hurricane", "storm", "rainfall", "snow", "heat", "cold", "climate"]
    geo_terms = ["military", "conflict", "war", "invasion", "troops", "nato", "china", "russia", "iran", "missile"]
    political_terms = ["president", "congress", "senate", "election", "vote", "poll", "governor", "democrat", "republican", "biden", "trump"]
    economic_terms = ["fed", "interest rate", "gdp", "inflation", "unemployment", "jobs", "stock", "s&p", "nasdaq", "earnings", "recession"]

    for terms, cat in [
        (weather_terms, "weather"),
        (geo_terms, "geopolitical"),
        (political_terms, "political"),
        (economic_terms, "economic"),
    ]:
        if any(t in title_lower for t in terms):
            return cat

    return "general"


async def scan_markets(client: KalshiClient) -> list[dict]:
    """Scan all active Kalshi markets and return a shortlist of tradeable opportunities.

    Returns:
        List of market dicts with scoring metadata, sorted by opportunity score.
    """
    logger.info("Starting market scan...")

    now = datetime.now(timezone.utc)
    min_close = int((now + timedelta(days=MIN_DAYS_TO_CLOSE)).timestamp())
    max_close = int((now + timedelta(days=MAX_DAYS_TO_CLOSE)).timestamp())

    all_markets = []
    cursor = None

    # Paginate through all markets
    while True:
        result = await client.get_markets(
            limit=200,
            cursor=cursor,
            status="open",
            min_close_ts=min_close,
            max_close_ts=max_close,
        )

        markets = result.get("markets", [])
        if not markets:
            break

        all_markets.extend(markets)
        cursor = result.get("cursor")
        if not cursor:
            break

    logger.info(f"Found {len(all_markets)} active markets in date range")

    # Score and filter markets
    shortlist = []
    for market in all_markets:
        score = _score_market(market)
        if score is None:
            continue

        market_data = {
            "id": market["ticker"],
            "ticker": market["ticker"],
            "title": market.get("title", market["ticker"]),
            "category": _classify_market(
                market.get("title", ""),
                market.get("category", ""),
            ),
            "close_time": market.get("close_time", ""),
            "yes_price": market.get("yes_ask", 0) / 100.0 if market.get("yes_ask") else 0.5,
            "no_price": market.get("no_ask", 0) / 100.0 if market.get("no_ask") else 0.5,
            "volume": market.get("volume", 0),
            "liquidity": market.get("open_interest", 0),
            "spread": score["spread"],
            "opportunity_score": score["total"],
            "flags": score["flags"],
        }

        shortlist.append(market_data)

        # Upsert market into DB
        execute(
            """INSERT INTO markets (id, ticker, title, category, close_time, last_scanned, yes_price, no_price, volume, liquidity)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                last_scanned=excluded.last_scanned,
                yes_price=excluded.yes_price,
                no_price=excluded.no_price,
                volume=excluded.volume,
                liquidity=excluded.liquidity""",
            (
                market_data["id"],
                market_data["ticker"],
                market_data["title"],
                market_data["category"],
                market_data["close_time"],
                now.isoformat(),
                market_data["yes_price"],
                market_data["no_price"],
                market_data["volume"],
                market_data["liquidity"],
            ),
        )

    # Sort by opportunity score, take top N
    shortlist.sort(key=lambda m: m["opportunity_score"], reverse=True)
    shortlist = shortlist[:MAX_SHORTLIST]

    logger.info(f"Shortlisted {len(shortlist)} markets for analysis")
    for m in shortlist[:5]:
        logger.info(f"  [{m['category']}] {m['title']} (score: {m['opportunity_score']:.2f})")

    return shortlist


def _score_market(market: dict) -> Optional[dict]:
    """Score a market for trading opportunity. Returns None if filtered out."""
    volume = market.get("volume", 0)
    open_interest = market.get("open_interest", 0)

    # Filter: minimum liquidity
    if open_interest < MIN_LIQUIDITY:
        return None

    yes_ask = (market.get("yes_ask") or 50) / 100.0
    yes_bid = (market.get("yes_bid") or 50) / 100.0
    spread = abs(yes_ask - yes_bid)

    flags = []

    # Flag wide spreads (inefficiency = opportunity)
    if spread >= MIN_SPREAD_FLAG:
        flags.append("wide_spread")

    # Score components
    liquidity_score = min(open_interest / 10000, 1.0)  # Normalize to 0-1
    volume_score = min(volume / 5000, 1.0)
    spread_score = min(spread / 0.20, 1.0)  # Wider spread = more opportunity

    # Markets near 50/50 are more interesting (more room for edge)
    mid_price = (yes_ask + yes_bid) / 2
    uncertainty_score = 1.0 - abs(mid_price - 0.5) * 2  # Peaks at 0.5

    total = (
        liquidity_score * 0.25
        + volume_score * 0.20
        + spread_score * 0.30
        + uncertainty_score * 0.25
    )

    return {
        "total": total,
        "spread": spread,
        "flags": flags,
        "liquidity_score": liquidity_score,
        "volume_score": volume_score,
    }
