"""Step 2: Research Agents - Parallel data gathering for each flagged market."""

import asyncio
import json
import logging
from typing import Optional

from prophet.data.weather import get_weather_data, coords_for_city
from prophet.data.geo import get_geo_data
from prophet.data.political import get_political_data
from prophet.data.news import get_news_data
from prophet.data.markets import get_economic_data

logger = logging.getLogger("prophet.researcher")


async def research_market(market: dict) -> dict:
    """Run research agent for a single market.

    Routes to appropriate data sources based on market category.
    Returns compiled research dossier.
    """
    category = market.get("category", "general")
    title = market.get("title", "")
    ticker = market.get("ticker", "")

    logger.info(f"Researching [{category}] {title}")

    # Always get news for every market
    news_task = get_news_data(title)

    # Category-specific data
    if category == "weather":
        specific_task = _research_weather(title)
    elif category == "geopolitical":
        specific_task = _research_geopolitical(title)
    elif category == "political":
        specific_task = _research_political(title)
    elif category == "economic":
        specific_task = _research_economic(title)
    else:
        specific_task = _research_general(title)

    news_data, specific_data = await asyncio.gather(
        news_task,
        specific_task,
        return_exceptions=True,
    )

    dossier = {
        "market": {
            "ticker": ticker,
            "title": title,
            "category": category,
            "yes_price": market.get("yes_price", 0),
            "no_price": market.get("no_price", 0),
            "volume": market.get("volume", 0),
            "close_time": market.get("close_time", ""),
        },
        "news": news_data if isinstance(news_data, dict) else None,
        "category_data": specific_data if isinstance(specific_data, dict) else None,
        "data_sources_used": [],
    }

    # Track which sources returned data
    if isinstance(news_data, dict):
        for key, val in news_data.items():
            if val is not None:
                dossier["data_sources_used"].append(key)
    if isinstance(specific_data, dict):
        for key, val in specific_data.items():
            if val is not None:
                dossier["data_sources_used"].append(key)

    logger.info(f"Research complete for {ticker}: {len(dossier['data_sources_used'])} sources")
    return dossier


async def _research_weather(title: str) -> dict:
    """Pull weather data for weather-related markets."""
    # Try to extract city from title
    title_lower = title.lower()
    lat, lon = 40.7128, -74.0060  # Default: NYC

    for city, coords in [
        (city, coords_for_city(city))
        for city in ["nyc", "new york", "chicago", "la", "los angeles",
                     "miami", "houston", "phoenix", "denver", "seattle",
                     "boston", "atlanta", "dallas", "dc", "washington",
                     "philadelphia", "san diego", "san antonio"]
        if coords_for_city(city) is not None
    ]:
        if city in title_lower:
            lat, lon = coords
            break

    return await get_weather_data(lat, lon)


async def _research_geopolitical(title: str) -> dict:
    """Pull geopolitical data for conflict/military markets."""
    return await get_geo_data(keywords=title)


async def _research_political(title: str) -> dict:
    """Pull political data for election/policy markets."""
    return await get_political_data(title)


async def _research_economic(title: str) -> dict:
    """Pull economic data for financial markets."""
    return await get_economic_data(title)


async def _research_general(title: str) -> dict:
    """General research: just enhanced news search."""
    return await get_news_data(title)


async def research_all_markets(markets: list[dict]) -> list[dict]:
    """Run research agents in parallel for all shortlisted markets.

    Args:
        markets: List of market dicts from scanner.

    Returns:
        List of research dossiers, one per market.
    """
    logger.info(f"Starting parallel research for {len(markets)} markets")

    # Run all research in parallel with semaphore to limit concurrency
    sem = asyncio.Semaphore(5)  # Max 5 concurrent research agents

    async def bounded_research(market):
        async with sem:
            try:
                return await research_market(market)
            except Exception as e:
                logger.error(f"Research failed for {market.get('ticker')}: {e}")
                return {
                    "market": market,
                    "news": None,
                    "category_data": None,
                    "data_sources_used": [],
                    "error": str(e),
                }

    dossiers = await asyncio.gather(
        *[bounded_research(m) for m in markets],
        return_exceptions=True,
    )

    # Filter out exceptions
    valid = [d for d in dossiers if isinstance(d, dict)]
    logger.info(f"Research complete: {len(valid)}/{len(markets)} successful")
    return valid
