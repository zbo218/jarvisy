"""Geopolitical data sources: ADS-B Exchange, MarineTraffic, SAM.gov."""

import logging
from typing import Optional

import aiohttp

logger = logging.getLogger("prophet.data.geo")

# ADS-B Exchange - aircraft tracking
ADSB_URL = "https://opendata.adsb.fi/api/v2"
# SAM.gov - government contracts
SAM_URL = "https://api.sam.gov/opportunities/v2/search"


async def get_military_flights(bounds: dict = None) -> Optional[dict]:
    """Get military/government aircraft from ADS-B Exchange open data.

    Args:
        bounds: Optional dict with lat_min, lat_max, lon_min, lon_max
    """
    try:
        async with aiohttp.ClientSession() as session:
            # Get military aircraft (type designator filter)
            url = f"{ADSB_URL}/mil"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    logger.warning(f"ADS-B returned {resp.status}")
                    return None
                data = await resp.json()

            aircraft = data.get("ac", [])

            if bounds:
                aircraft = [
                    ac for ac in aircraft
                    if (
                        ac.get("lat") and ac.get("lon")
                        and bounds["lat_min"] <= ac["lat"] <= bounds["lat_max"]
                        and bounds["lon_min"] <= ac["lon"] <= bounds["lon_max"]
                    )
                ]

            return {
                "source": "adsb_exchange",
                "total_military_aircraft": len(aircraft),
                "aircraft": [
                    {
                        "hex": ac.get("hex", ""),
                        "type": ac.get("t", "unknown"),
                        "callsign": ac.get("flight", "").strip(),
                        "altitude": ac.get("alt_baro", 0),
                        "speed": ac.get("gs", 0),
                        "lat": ac.get("lat"),
                        "lon": ac.get("lon"),
                        "squawk": ac.get("squawk", ""),
                    }
                    for ac in aircraft[:100]  # Cap at 100 for context size
                ],
            }
    except Exception as e:
        logger.error(f"ADS-B error: {e}")
        return None


async def get_ship_positions(area: str = "US") -> Optional[dict]:
    """Get ship position data from MarineTraffic free endpoints.

    Note: MarineTraffic's free API is limited. We use their public AIS data.
    """
    # MarineTraffic free tier is very limited - use alternative free AIS sources
    AIS_URL = "https://meri.digitraffic.fi/api/ais/v1/locations"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                AIS_URL,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.warning(f"AIS returned {resp.status}")
                    return None
                data = await resp.json()

            features = data.get("features", [])[:50]
            return {
                "source": "ais_public",
                "vessel_count": len(features),
                "vessels": [
                    {
                        "mmsi": f["mmsi"] if "mmsi" in f else f.get("properties", {}).get("mmsi"),
                        "speed": f.get("properties", {}).get("sog", 0),
                        "heading": f.get("properties", {}).get("heading", 0),
                        "nav_status": f.get("properties", {}).get("navStat", 0),
                        "lat": f.get("geometry", {}).get("coordinates", [0, 0])[1],
                        "lon": f.get("geometry", {}).get("coordinates", [0, 0])[0],
                    }
                    for f in features
                ],
            }
    except Exception as e:
        logger.error(f"AIS/MarineTraffic error: {e}")
        return None


async def get_government_contracts(keywords: str, limit: int = 10) -> Optional[dict]:
    """Search SAM.gov for government contract opportunities."""
    params = {
        "api_key": "DEMO_KEY",  # SAM.gov allows DEMO_KEY for limited use
        "q": keywords,
        "limit": limit,
        "postedFrom": "",
        "postedTo": "",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                SAM_URL,
                params=params,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.warning(f"SAM.gov returned {resp.status}")
                    return None
                data = await resp.json()

            opportunities = data.get("opportunitiesData", [])
            return {
                "source": "sam_gov",
                "total": data.get("totalRecords", 0),
                "contracts": [
                    {
                        "title": opp.get("title", ""),
                        "department": opp.get("department", ""),
                        "type": opp.get("type", ""),
                        "posted_date": opp.get("postedDate", ""),
                        "response_deadline": opp.get("responseDeadLine", ""),
                        "description": opp.get("description", "")[:500],
                    }
                    for opp in opportunities
                ],
            }
    except Exception as e:
        logger.error(f"SAM.gov error: {e}")
        return None


async def get_geo_data(keywords: str = "") -> dict:
    """Aggregate geopolitical data from all sources."""
    import asyncio

    flights, ships, contracts = await asyncio.gather(
        get_military_flights(),
        get_ship_positions(),
        get_government_contracts(keywords) if keywords else _empty_result(),
        return_exceptions=True,
    )

    result = {"military_flights": None, "ship_positions": None, "gov_contracts": None}
    if isinstance(flights, dict):
        result["military_flights"] = flights
    if isinstance(ships, dict):
        result["ship_positions"] = ships
    if isinstance(contracts, dict):
        result["gov_contracts"] = contracts

    return result


async def _empty_result():
    return None
