"""Step 1: Market Scanner - Scans Kalshi markets every 15 minutes."""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from prophet.kalshi_client import KalshiClient
from prophet.db import execute, execute_insert

logger = logging.getLogger("prophet.scanner")

# Filter criteria
MIN_VOLUME = 100  # Minimum volume (lower to catch more short-term markets)
MIN_DAYS_TO_CLOSE = 0  # Include same-day markets (sports, weather)
MAX_DAYS_TO_CLOSE = 14  # Prioritize fast-resolving markets
MAX_SHORTLIST = 20


def _classify_market(title: str, category: str = "") -> str:
    """Classify market into a topic category for research routing."""
    title_lower = (title + " " + (category or "")).lower()

    sports_terms = ["nba", "nfl", "nhl", "mlb", "basketball", "football", "hockey", "baseball",
                     "game", "series", "playoff", "championship", "wins", "points", "rebounds",
                     "assists", "touchdowns", "goals", "lakers", "celtics", "warriors", "knicks",
                     "chiefs", "eagles", "cowboys", "yankees", "dodgers", "mma", "ufc", "boxing",
                     "f1", "formula", "serie a", "la liga", "premier league"]
    weather_terms = ["temperature", "weather", "hurricane", "storm", "rainfall", "snow", "heat", "cold", "climate", "warming", "highest temp", "lowest temp", "rain"]
    geo_terms = ["military", "conflict", "war", "invasion", "troops", "nato", "china", "russia", "iran", "missile", "mars", "volcano"]
    political_terms = ["president", "congress", "senate", "election", "vote", "poll", "governor", "democrat", "republican", "biden", "trump", "pope", "minister", "politics"]
    economic_terms = ["fed", "interest rate", "gdp", "inflation", "unemployment", "jobs", "stock", "s&p", "nasdaq", "earnings", "recession"]

    for terms, cat in [
        (sports_terms, "sports"),
        (weather_terms, "weather"),
        (geo_terms, "geopolitical"),
        (political_terms, "political"),
        (economic_terms, "economic"),
    ]:
        if any(t in title_lower for t in terms):
            return cat

    return "general"


def _parse_dollar(val) -> float:
    """Parse Kalshi dollar/float value."""
    if val is None:
        return 0.0
    if isinstance(val, str):
        return float(val.replace("$", "").replace(",", "")) if val.strip() else 0.0
    return float(val)


async def scan_markets(client: KalshiClient) -> list[dict]:
    """Scan Kalshi events and markets, return shortlist of tradeable opportunities."""
    logger.info("Starting market scan...")

    now = datetime.now(timezone.utc)

    # Step 1: Get events (parent containers for markets)
    all_events = []

    # First: grab short-term markets (sports, weather) that resolve fast
    short_term_series = [
        "KXNBA", "KXNFL", "KXNHL", "KXMLB", "KXSOCCER", "KXMMA",
        "KXHIGHNY", "KXHIGHCHI", "KXHIGHLA", "KXHIGHMIA", "KXHIGHDC",
        "KXHIGHDAL", "KXHIGHHOU", "KXHIGHDEN", "KXHIGHSEA", "KXHIGHPHX",
        "KXLOWNY", "KXLOWCHI", "KXRAINNY", "KXRAINCHI", "KXRAINLA",
        "KXFED", "KXCPI", "KXGDP", "KXJOBS",
    ]
    for series in short_term_series:
        try:
            result = await client._request("GET", "/events", params={
                "limit": 5, "status": "open", "series_ticker": series,
            })
            events = result.get("events", [])
            all_events.extend(events)
        except Exception:
            pass

    logger.info(f"  Short-term scan: found {len(all_events)} events")

    # Then: general events
    cursor = None
    for page in range(3):
        try:
            params = {"limit": 100, "status": "open"}
            if cursor:
                params["cursor"] = cursor
            result = await client._request("GET", "/events", params=params)
        except Exception as e:
            logger.warning(f"Events fetch failed on page {page + 1}: {e}")
            break

        events = result.get("events", [])
        if not events:
            break
        all_events.extend(events)
        logger.info(f"  Events page {page + 1}: fetched {len(events)} (total: {len(all_events)})")
        cursor = result.get("cursor")
        if not cursor:
            break

    logger.info(f"Found {len(all_events)} events")

    # Step 2: For each event, get its markets and score them
    shortlist = []
    for event in all_events:
        event_ticker = event.get("event_ticker", "")
        event_title = event.get("title", "")
        event_category = event.get("category", "")

        try:
            mr = await client._request(
                "GET", "/markets",
                params={"event_ticker": event_ticker, "limit": 10},
            )
        except Exception as e:
            logger.debug(f"Market fetch failed for {event_ticker}: {e}")
            continue

        for market in mr.get("markets", []):
            # Skip MVE/parlay markets
            if market.get("mve_collection_ticker"):
                continue

            score = _score_market(market, now)
            if score is None:
                continue

            yes_price = _parse_dollar(market.get("yes_ask_dollars") or 0.5)
            no_price = _parse_dollar(market.get("no_ask_dollars") or 0.5)
            yes_bid = _parse_dollar(market.get("yes_bid_dollars") or 0)
            volume = _parse_dollar(market.get("volume_fp") or 0)

            market_data = {
                "id": market["ticker"],
                "ticker": market["ticker"],
                "title": event_title or market.get("title", market["ticker"]),
                "category": _classify_market(event_title, event_category),
                "close_time": market.get("close_time", ""),
                "yes_price": yes_price,
                "no_price": no_price,
                "volume": volume,
                "liquidity": volume,  # Use volume as proxy since liquidity_dollars is always 0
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
        logger.info(f"  [{m['category']}] {m['title'][:60]} (score: {m['opportunity_score']:.2f}, vol: {m['volume']:.0f})")

    return shortlist


def _score_market(market: dict, now: datetime) -> Optional[dict]:
    """Score a market for trading opportunity. Returns None if filtered out."""
    # Skip MVE/parlay markets
    if market.get("mve_collection_ticker"):
        return None

    volume = _parse_dollar(market.get("volume_fp") or 0)

    # Filter: minimum volume
    if volume < MIN_VOLUME:
        return None

    yes_ask = _parse_dollar(market.get("yes_ask_dollars") or 0)
    yes_bid = _parse_dollar(market.get("yes_bid_dollars") or 0)

    # Skip markets with no active orderbook
    if yes_ask == 0 and yes_bid == 0:
        return None

    spread = abs(yes_ask - yes_bid)

    # Time to close filter
    close_time = market.get("close_time", "")
    try:
        close_dt = datetime.fromisoformat(close_time.replace("Z", "+00:00"))
        days_to_close = (close_dt - now).total_seconds() / 86400
        if days_to_close < MIN_DAYS_TO_CLOSE or days_to_close > MAX_DAYS_TO_CLOSE:
            return None
    except (ValueError, TypeError):
        pass  # Allow markets without parseable close time

    flags = []
    if spread >= 0.08:
        flags.append("wide_spread")

    # Score components
    volume_score = min(volume / 50000, 1.0)
    spread_score = min(spread / 0.20, 1.0)  # Wider spread = more opportunity

    # Markets near 50/50 have most room for edge
    mid_price = (yes_ask + yes_bid) / 2 if (yes_ask + yes_bid) > 0 else 0.5
    uncertainty_score = 1.0 - abs(mid_price - 0.5) * 2  # Peaks at 0.5

    total = (
        volume_score * 0.35
        + spread_score * 0.35
        + uncertainty_score * 0.30
    )

    return {
        "total": total,
        "spread": spread,
        "flags": flags,
        "volume_score": volume_score,
    }
