"""Financial/economic data sources: SEC EDGAR."""

import logging
from typing import Optional
from datetime import datetime, timedelta

import aiohttp

logger = logging.getLogger("prophet.data.markets")

EDGAR_BASE = "https://efts.sec.gov/LATEST/search-index"
EDGAR_FILINGS = "https://efts.sec.gov/LATEST/search"
EDGAR_INSIDER = "https://www.sec.gov/cgi-bin/browse-edgar"

# Full-text search endpoint
EDGAR_SEARCH_URL = "https://efts.sec.gov/LATEST/search"


async def get_recent_filings(
    query: str,
    form_types: list[str] = None,
    days: int = 30,
    limit: int = 20,
) -> Optional[dict]:
    """Search SEC EDGAR for recent filings.

    Args:
        query: Search term (company name, ticker, etc.)
        form_types: Filter by form type (e.g., ['4', '8-K', '10-Q'])
        days: How many days back to search
        limit: Max results
    """
    form_types = form_types or ["4", "8-K"]  # Insider trades + current reports

    from_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    to_date = datetime.now().strftime("%Y-%m-%d")

    params = {
        "q": query,
        "dateRange": "custom",
        "startdt": from_date,
        "enddt": to_date,
        "forms": ",".join(form_types),
    }

    headers = {
        "User-Agent": "Prophet-Bot/1.0 research@example.com",
        "Accept": "application/json",
    }

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(
                EDGAR_SEARCH_URL,
                params=params,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.warning(f"EDGAR returned {resp.status}")
                    return None
                data = await resp.json()

        hits = data.get("hits", {}).get("hits", [])
        filings = []
        for hit in hits[:limit]:
            source = hit.get("_source", {})
            filings.append({
                "form_type": source.get("form_type", ""),
                "entity_name": source.get("entity_name", ""),
                "file_date": source.get("file_date", ""),
                "display_names": source.get("display_names", []),
                "file_description": source.get("file_description", ""),
            })

        return {
            "source": "sec_edgar",
            "query": query,
            "total_hits": data.get("hits", {}).get("total", {}).get("value", 0),
            "filings": filings,
        }
    except Exception as e:
        logger.error(f"EDGAR error: {e}")
        return None


async def get_insider_trades(company: str, days: int = 30) -> Optional[dict]:
    """Get insider trading data (Form 4 filings) from EDGAR."""
    return await get_recent_filings(
        query=company,
        form_types=["4"],
        days=days,
        limit=30,
    )


async def get_corporate_events(company: str, days: int = 30) -> Optional[dict]:
    """Get 8-K filings (material events) from EDGAR."""
    return await get_recent_filings(
        query=company,
        form_types=["8-K"],
        days=days,
        limit=20,
    )


async def get_economic_data(topic: str) -> dict:
    """Aggregate economic/financial data."""
    import asyncio

    insider, events = await asyncio.gather(
        get_insider_trades(topic),
        get_corporate_events(topic),
        return_exceptions=True,
    )

    result = {"insider_trades": None, "corporate_events": None}
    if isinstance(insider, dict):
        result["insider_trades"] = insider
    if isinstance(events, dict):
        result["corporate_events"] = events

    return result
