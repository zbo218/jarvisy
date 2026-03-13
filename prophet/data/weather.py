"""Weather data sources: Open-Meteo + NOAA/NWS."""

import logging
from typing import Optional

import aiohttp

logger = logging.getLogger("prophet.data.weather")

# Open-Meteo API (no key needed)
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# NOAA/NWS API (no key needed)
NWS_URL = "https://api.weather.gov"


async def get_forecast(
    latitude: float,
    longitude: float,
    days: int = 7,
) -> Optional[dict]:
    """Get weather forecast from Open-Meteo.

    Returns daily temperature, precipitation, and wind data.
    """
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,windspeed_10m_max,weathercode",
        "hourly": "temperature_2m,precipitation,windspeed_10m",
        "temperature_unit": "fahrenheit",
        "windspeed_unit": "mph",
        "precipitation_unit": "inch",
        "forecast_days": days,
        "timezone": "America/New_York",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(OPEN_METEO_URL, params=params) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return {
                        "source": "open-meteo",
                        "daily": data.get("daily", {}),
                        "hourly": data.get("hourly", {}),
                        "location": {
                            "latitude": latitude,
                            "longitude": longitude,
                        },
                    }
                logger.warning(f"Open-Meteo returned {resp.status}")
                return None
    except Exception as e:
        logger.error(f"Open-Meteo error: {e}")
        return None


async def get_nws_forecast(latitude: float, longitude: float) -> Optional[dict]:
    """Get forecast from NOAA/NWS as backup.

    NWS requires a two-step process: get grid point, then get forecast.
    """
    headers = {"User-Agent": "Prophet-Bot/1.0 (prediction-market-research)"}

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            # Step 1: Get grid point
            point_url = f"{NWS_URL}/points/{latitude},{longitude}"
            async with session.get(point_url) as resp:
                if resp.status != 200:
                    logger.warning(f"NWS points returned {resp.status}")
                    return None
                point_data = await resp.json()

            forecast_url = point_data["properties"]["forecast"]

            # Step 2: Get forecast
            async with session.get(forecast_url) as resp:
                if resp.status != 200:
                    logger.warning(f"NWS forecast returned {resp.status}")
                    return None
                forecast_data = await resp.json()

            periods = forecast_data.get("properties", {}).get("periods", [])
            return {
                "source": "nws",
                "periods": [
                    {
                        "name": p["name"],
                        "temperature": p["temperature"],
                        "unit": p["temperatureUnit"],
                        "wind_speed": p["windSpeed"],
                        "wind_direction": p["windDirection"],
                        "forecast": p["detailedForecast"],
                    }
                    for p in periods[:14]  # 7 days of day/night
                ],
            }
    except Exception as e:
        logger.error(f"NWS error: {e}")
        return None


async def get_weather_data(latitude: float, longitude: float) -> dict:
    """Get weather data from both sources."""
    import asyncio

    open_meteo, nws = await asyncio.gather(
        get_forecast(latitude, longitude),
        get_nws_forecast(latitude, longitude),
        return_exceptions=True,
    )

    result = {"open_meteo": None, "nws": None}
    if isinstance(open_meteo, dict):
        result["open_meteo"] = open_meteo
    if isinstance(nws, dict):
        result["nws"] = nws

    return result


# Common US city coordinates for weather markets
CITY_COORDS = {
    "new york": (40.7128, -74.0060),
    "nyc": (40.7128, -74.0060),
    "los angeles": (34.0522, -118.2437),
    "la": (34.0522, -118.2437),
    "chicago": (41.8781, -87.6298),
    "houston": (29.7604, -95.3698),
    "phoenix": (33.4484, -112.0740),
    "philadelphia": (39.9526, -75.1652),
    "san antonio": (29.4241, -98.4936),
    "san diego": (32.7157, -117.1611),
    "dallas": (32.7767, -96.7970),
    "miami": (25.7617, -80.1918),
    "atlanta": (33.7490, -84.3880),
    "boston": (42.3601, -71.0589),
    "seattle": (47.6062, -122.3321),
    "denver": (39.7392, -104.9903),
    "washington": (38.9072, -77.0369),
    "dc": (38.9072, -77.0369),
}


def coords_for_city(city: str) -> Optional[tuple]:
    """Look up coordinates for a city name."""
    return CITY_COORDS.get(city.lower().strip())
