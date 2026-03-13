"""Sports data sources: ESPN API (injuries, odds, stats) + sportsbook odds comparison."""

import logging
from typing import Optional
from datetime import datetime

import aiohttp

logger = logging.getLogger("prophet.data.sports")


def american_to_probability(odds: int) -> float:
    """Convert American odds to implied probability.

    American odds examples:
        -110 → risk $110 to win $100 → 52.4% implied probability
        +150 → risk $100 to win $150 → 40.0% implied probability
        -200 → risk $200 to win $100 → 66.7% implied probability
        +200 → risk $100 to win $200 → 33.3% implied probability

    Kalshi prices are already probabilities ($0.55 = 55%).
    """
    if odds < 0:
        # Favorite: -110 means bet $110 to win $100
        return abs(odds) / (abs(odds) + 100)
    elif odds > 0:
        # Underdog: +150 means bet $100 to win $150
        return 100 / (odds + 100)
    else:
        return 0.5


def decimal_to_probability(odds: float) -> float:
    """Convert decimal odds (1.91, 2.50) to implied probability."""
    if odds <= 1.0:
        return 1.0
    return 1.0 / odds


def kalshi_to_probability(price_cents: float) -> float:
    """Convert Kalshi price to probability. Already a probability — just validate range."""
    return max(0.01, min(0.99, price_cents))


def compare_odds(sportsbook_odds: int, kalshi_price: float) -> dict:
    """Compare sportsbook American odds against Kalshi price.

    Returns edge analysis: positive edge means Kalshi is underpriced relative to sportsbooks.

    Args:
        sportsbook_odds: American odds from DraftKings/FanDuel (e.g., -110, +150)
        kalshi_price: Kalshi YES price as decimal (e.g., 0.55)
    """
    book_prob = american_to_probability(sportsbook_odds)
    kalshi_prob = kalshi_to_probability(kalshi_price)

    edge = book_prob - kalshi_prob  # Positive = Kalshi underpriced = buy YES
    return {
        "sportsbook_implied_prob": round(book_prob, 4),
        "kalshi_implied_prob": round(kalshi_prob, 4),
        "edge": round(edge, 4),
        "direction": "buy_yes" if edge > 0 else "buy_no",
        "sportsbook_odds": sportsbook_odds,
        "kalshi_price": kalshi_price,
    }

# ESPN undocumented API (free, no key needed)
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"

# The Odds API (free tier: 500 requests/month, no key needed for sample)
ODDS_API_URL = "https://api.the-odds-api.com/v4/sports"


async def get_nba_scoreboard() -> Optional[dict]:
    """Get today's NBA games with odds and status."""
    url = f"{ESPN_BASE}/basketball/nba/scoreboard"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    logger.warning(f"ESPN NBA scoreboard returned {resp.status}")
                    return None
                data = await resp.json()

        events = data.get("events", [])
        games = []
        for event in events:
            competition = event.get("competitions", [{}])[0]
            teams = competition.get("competitors", [])

            home = away = None
            for team in teams:
                info = {
                    "name": team.get("team", {}).get("displayName", ""),
                    "abbrev": team.get("team", {}).get("abbreviation", ""),
                    "score": team.get("score", "0"),
                    "record": team.get("records", [{}])[0].get("summary", "") if team.get("records") else "",
                    "home_away": team.get("homeAway", ""),
                }
                if team.get("homeAway") == "home":
                    home = info
                else:
                    away = info

            odds = competition.get("odds", [{}])[0] if competition.get("odds") else {}

            # ESPN spread format: "LAL -3.5" — extract and convert
            spread_str = odds.get("details", "")
            over_under = odds.get("overUnder", "")

            # ESPN sometimes provides moneyline odds — convert to probability
            home_ml = odds.get("homeTeamOdds", {}).get("moneyLine")
            away_ml = odds.get("awayTeamOdds", {}).get("moneyLine")
            home_prob = american_to_probability(int(home_ml)) if home_ml else None
            away_prob = american_to_probability(int(away_ml)) if away_ml else None

            games.append({
                "id": event.get("id", ""),
                "name": event.get("name", ""),
                "date": event.get("date", ""),
                "status": event.get("status", {}).get("type", {}).get("name", ""),
                "home": home,
                "away": away,
                "spread": spread_str,
                "over_under": over_under,
                "home_moneyline": home_ml,
                "away_moneyline": away_ml,
                "home_win_probability": round(home_prob, 4) if home_prob else None,
                "away_win_probability": round(away_prob, 4) if away_prob else None,
                "provider": odds.get("provider", {}).get("name", ""),
                "note": "Probabilities converted from American moneyline odds. Compare directly with Kalshi price.",
            })

        return {
            "source": "espn_nba",
            "date": datetime.now().strftime("%Y-%m-%d"),
            "game_count": len(games),
            "games": games,
        }
    except Exception as e:
        logger.error(f"ESPN NBA error: {e}")
        return None


async def get_nfl_scoreboard() -> Optional[dict]:
    """Get today's NFL games."""
    url = f"{ESPN_BASE}/football/nfl/scoreboard"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()

        events = data.get("events", [])
        games = []
        for event in events:
            competition = event.get("competitions", [{}])[0]
            teams = competition.get("competitors", [])
            odds = competition.get("odds", [{}])[0] if competition.get("odds") else {}

            home = away = None
            for team in teams:
                info = {
                    "name": team.get("team", {}).get("displayName", ""),
                    "abbrev": team.get("team", {}).get("abbreviation", ""),
                    "score": team.get("score", "0"),
                    "record": team.get("records", [{}])[0].get("summary", "") if team.get("records") else "",
                }
                if team.get("homeAway") == "home":
                    home = info
                else:
                    away = info

            games.append({
                "name": event.get("name", ""),
                "date": event.get("date", ""),
                "status": event.get("status", {}).get("type", {}).get("name", ""),
                "home": home,
                "away": away,
                "spread": odds.get("details", ""),
                "over_under": odds.get("overUnder", ""),
            })

        return {
            "source": "espn_nfl",
            "game_count": len(games),
            "games": games,
        }
    except Exception as e:
        logger.error(f"ESPN NFL error: {e}")
        return None


async def get_injuries(sport: str = "basketball", league: str = "nba") -> Optional[dict]:
    """Get injury reports from ESPN."""
    url = f"{ESPN_BASE}/{sport}/{league}/injuries"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    logger.warning(f"ESPN injuries returned {resp.status}")
                    return None
                data = await resp.json()

        teams = data.get("injuries", [])
        all_injuries = []
        for team_data in teams:
            team_name = team_data.get("team", {}).get("displayName", "")
            for injury in team_data.get("injuries", []):
                athlete = injury.get("athlete", {})
                all_injuries.append({
                    "team": team_name,
                    "player": athlete.get("displayName", ""),
                    "position": athlete.get("position", {}).get("abbreviation", ""),
                    "status": injury.get("status", ""),
                    "type": injury.get("type", {}).get("description", "") if injury.get("type") else "",
                    "detail": injury.get("longComment", "") or injury.get("shortComment", ""),
                    "date": injury.get("date", ""),
                })

        return {
            "source": f"espn_{league}_injuries",
            "total_injuries": len(all_injuries),
            "injuries": all_injuries[:50],  # Cap for context size
        }
    except Exception as e:
        logger.error(f"ESPN injuries error: {e}")
        return None


async def get_team_stats(sport: str = "basketball", league: str = "nba", team_id: str = None) -> Optional[dict]:
    """Get team standings/stats from ESPN."""
    url = f"{ESPN_BASE}/{sport}/{league}/standings"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()

        standings = []
        for group in data.get("children", []):
            for entry in group.get("standings", {}).get("entries", []):
                team = entry.get("team", {})
                stats = {s.get("name", ""): s.get("displayValue", "") for s in entry.get("stats", [])}
                standings.append({
                    "team": team.get("displayName", ""),
                    "abbrev": team.get("abbreviation", ""),
                    "wins": stats.get("wins", "0"),
                    "losses": stats.get("losses", "0"),
                    "win_pct": stats.get("winPercent", "0"),
                    "streak": stats.get("streak", ""),
                    "point_diff": stats.get("pointDifferential", "0"),
                })

        return {
            "source": f"espn_{league}_standings",
            "teams": standings,
        }
    except Exception as e:
        logger.error(f"ESPN standings error: {e}")
        return None


async def get_draftkings_odds(sport: str = "basketball_nba") -> Optional[dict]:
    """Get DraftKings odds from The Odds API (free tier, no key for demo).

    Compares sportsbook lines against Kalshi for edge detection.
    """
    # Map sport names
    sport_map = {
        "nba": "basketball_nba",
        "nfl": "americanfootball_nfl",
        "nhl": "icehockey_nhl",
        "mlb": "baseball_mlb",
    }
    sport_key = sport_map.get(sport, sport)

    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds"
    params = {
        "apiKey": "DEMO",  # Demo key gives sample data
        "regions": "us",
        "markets": "h2h,spreads,totals",
        "oddsFormat": "american",  # Request American odds so we can convert consistently
        "bookmakers": "draftkings,fanduel,betmgm",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    # Fallback: scrape DraftKings sportsbook public page
                    return await _scrape_dk_public(sport)
                data = await resp.json()

        games = []
        for game in data[:10]:
            bookmaker_odds = {}
            for bookmaker in game.get("bookmakers", []):
                name = bookmaker.get("title", "")
                for market in bookmaker.get("markets", []):
                    market_key = market.get("key", "")
                    outcomes = {}
                    for o in market.get("outcomes", []):
                        raw_price = o.get("price", 0)
                        # Convert American odds to implied probability
                        # American odds: -110, +150, etc.
                        # The API returns these as integers when oddsFormat=american
                        implied_prob = american_to_probability(int(raw_price)) if raw_price else 0
                        outcomes[o["name"]] = {
                            "american_odds": int(raw_price),
                            "implied_probability": round(implied_prob, 4),
                        }
                    bookmaker_odds[f"{name}_{market_key}"] = outcomes

            games.append({
                "home_team": game.get("home_team", ""),
                "away_team": game.get("away_team", ""),
                "commence_time": game.get("commence_time", ""),
                "odds": bookmaker_odds,
            })

        return {
            "source": "odds_api",
            "sport": sport_key,
            "note": "All odds converted from American to implied probability. Compare directly with Kalshi price (e.g., $0.55 = 55%)",
            "games": games,
        }
    except Exception as e:
        logger.error(f"Odds API error: {e}")
        return None


async def _scrape_dk_public(sport: str) -> Optional[dict]:
    """Fallback: scrape DraftKings public odds page."""
    dk_urls = {
        "nba": "https://sportsbook.draftkings.com/leagues/basketball/nba",
        "nfl": "https://sportsbook.draftkings.com/leagues/football/nfl",
    }
    url = dk_urls.get(sport)
    if not url:
        return None

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10),
                                   headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status != 200:
                    return None
                # DraftKings is a SPA, so we can't easily scrape odds from HTML
                # Return that we attempted but need JS rendering
                return {"source": "draftkings", "note": "SPA requires JS rendering", "url": url}
    except Exception as e:
        logger.error(f"DraftKings scrape error: {e}")
        return None


async def get_metaculus_forecasts(query: str) -> Optional[dict]:
    """Get superforecaster probability estimates from Metaculus API."""
    url = "https://www.metaculus.com/api2/questions/"
    params = {
        "search": query,
        "limit": 5,
        "status": "open",
        "order_by": "-activity",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10),
                                   headers={"User-Agent": "Prophet-Bot/1.0"}) as resp:
                if resp.status != 200:
                    logger.warning(f"Metaculus returned {resp.status}")
                    return None
                data = await resp.json()

        questions = data.get("results", [])
        forecasts = []
        for q in questions:
            community_prediction = q.get("community_prediction", {})
            metaculus_prediction = q.get("metaculus_prediction", {})

            forecasts.append({
                "title": q.get("title", ""),
                "url": q.get("url", ""),
                "community_probability": community_prediction.get("full", {}).get("q2") if community_prediction else None,
                "metaculus_probability": metaculus_prediction.get("full", {}).get("q2") if metaculus_prediction else None,
                "num_forecasters": q.get("number_of_forecasters", 0),
                "created": q.get("created_time", ""),
                "resolution_date": q.get("resolve_time", ""),
            })

        return {
            "source": "metaculus",
            "query": query,
            "forecasts": forecasts,
        }
    except Exception as e:
        logger.error(f"Metaculus error: {e}")
        return None


async def get_sports_data(market_title: str) -> dict:
    """Aggregate sports data for a market.

    Pulls NBA/NFL scoreboard, injuries, and standings based on market title.
    """
    import asyncio

    title_lower = market_title.lower()

    tasks = {}

    # Determine which sports data to pull
    if any(t in title_lower for t in ["nba", "basketball", "lakers", "celtics", "warriors",
                                       "knicks", "nets", "bucks", "heat", "mavs", "thunder"]):
        tasks["scoreboard"] = get_nba_scoreboard()
        tasks["injuries"] = get_injuries("basketball", "nba")
        tasks["standings"] = get_team_stats("basketball", "nba")

    elif any(t in title_lower for t in ["nfl", "football", "chiefs", "eagles", "cowboys",
                                         "49ers", "ravens", "bills", "dolphins"]):
        tasks["scoreboard"] = get_nfl_scoreboard()
        tasks["injuries"] = get_injuries("football", "nfl")
        tasks["standings"] = get_team_stats("football", "nfl")

    else:
        # Default: pull NBA (most active)
        tasks["scoreboard"] = get_nba_scoreboard()
        tasks["injuries"] = get_injuries("basketball", "nba")

    if not tasks:
        return {}

    keys = list(tasks.keys())
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)

    output = {}
    for key, result in zip(keys, results):
        if isinstance(result, dict):
            output[key] = result

    return output
