# Prophet 🔮

Autonomous AI prediction market trading bot for [Kalshi](https://kalshi.com). Scans markets every 15 minutes, pulls data from 10+ free sources, uses Claude AI + XGBoost to estimate true probabilities, and trades when it finds edge.

## Architecture

Prophet runs a 5-step pipeline every 15 minutes:

1. **Market Scanner** — Pulls all active Kalshi markets, filters by liquidity (>$1K), time to resolution (1-30 days), and flags unusual spreads/price moves. Outputs 10-20 markets.

2. **Research Agents** — Parallel agents scrape relevant data sources per market category:
   - Weather → Open-Meteo + NOAA/NWS
   - Geopolitical → ADS-B Exchange (military flights) + MarineTraffic + SAM.gov
   - Political → Congressional stock trades + Reddit sentiment
   - Economic → SEC EDGAR insider trades + corporate events
   - All → NewsAPI + Brave Search

3. **Prediction Engine** — Combines XGBoost (quantitative signals) with Claude AI (qualitative synthesis). Only proceeds if confidence gap vs market price >8%.

4. **Risk Agent** — Kelly Criterion position sizing (quarter Kelly). Hard limits: 5% max single bet, 20% max daily loss. Sends Telegram alert on every trade.

5. **Postmortem System** — After every resolved market: 5-point failure analysis, lessons saved to `lessons.json` (injected into future Claude prompts), Brier score tracking, weekly Telegram report.

## Setup

### 1. Clone and install

```bash
git clone https://github.com/zbo218/jarvisy.git
cd jarvisy
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your API keys
```

**Required:**
- `KALSHI_API_KEY_ID` — Your Kalshi API key ID
- `KALSHI_PRIVATE_KEY_PATH` — Path to your RSA private key (.pem file)
- `ANTHROPIC_API_KEY` — Claude API key

**Recommended:**
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` — For trade alerts and kill switch
- `NEWSAPI_KEY` — NewsAPI.org free tier key
- `BRAVE_API_KEY` — Brave Search API key

**Optional:**
- `REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET` — Reddit API credentials
- `PAPER_TRADE=true` — Paper trading mode (default: true)

### 3. Get Kalshi API keys

1. Go to [Kalshi Settings > API](https://kalshi.com/account/settings)
2. Generate an API key pair
3. Save the private key as a `.pem` file
4. Set `KALSHI_API_KEY_ID` and `KALSHI_PRIVATE_KEY_PATH` in `.env`

### 4. Set up Telegram (optional but recommended)

1. Message [@BotFather](https://t.me/BotFather) on Telegram
2. Create a new bot with `/newbot`
3. Copy the bot token to `TELEGRAM_BOT_TOKEN`
4. Message your bot, then visit `https://api.telegram.org/bot<TOKEN>/getUpdates` to find your chat ID
5. Set `TELEGRAM_CHAT_ID`

**Telegram commands:**
- `/stop` — Pause all trading (kill switch)
- `/resume` — Resume trading
- `/status` — Show bot status
- `/help` — Show commands

### 5. Run

```bash
# Start the bot (paper trading mode by default)
python -m prophet.main

# Start the dashboard (separate terminal)
uvicorn prophet.dashboard.app:app --host 0.0.0.0 --port 8000
```

### 6. Deploy to Railway (optional)

```bash
# Install Railway CLI: https://docs.railway.app/develop/cli
railway login
railway init
railway up
```

Set all environment variables in the Railway dashboard.

## Dashboard

Access at `http://localhost:8000` — shows:
- Current positions and P&L
- Trade history
- Brier score and calibration metrics
- Recent postmortems

Auto-refreshes every 60 seconds.

## Data Sources

| Source | Key Needed | Used For |
|--------|-----------|----------|
| Open-Meteo | No | Weather forecasts |
| NOAA/NWS | No | Weather backup |
| ADS-B Exchange | No | Military/private flights |
| MarineTraffic/AIS | No | Ship positions |
| SAM.gov | No | US government contracts |
| SEC EDGAR | No | Insider trades, 8-K filings |
| HouseStockWatcher | No | Congressional stock trades |
| NewsAPI | Yes (free tier) | News headlines |
| Brave Search | Yes (free tier) | News synthesis |
| Reddit | Yes (free) | Sentiment analysis |

## Risk Management

- **Kelly Criterion**: Quarter Kelly (25% of optimal) for conservative sizing
- **Max single bet**: 5% of bankroll
- **Max daily loss**: 20% of bankroll → auto-pause
- **Kill switch**: Telegram `/stop` command
- **Paper trading**: Default mode, no real money at risk

## File Structure

```
prophet/
├── main.py              # Entry point + scheduler
├── scanner.py           # Step 1: Market scanning
├── researcher.py        # Step 2: Parallel research agents
├── predictor.py         # Step 3: ML + Claude predictions
├── risk.py              # Step 4: Position sizing + execution
├── postmortem.py        # Step 5: Postmortem analysis
├── kalshi_client.py     # Kalshi API wrapper (RSA auth)
├── telegram_bot.py      # Telegram command handler
├── data/
│   ├── weather.py       # Open-Meteo + NOAA
│   ├── geo.py           # ADS-B + MarineTraffic + SAM.gov
│   ├── political.py     # Congressional trades + Reddit
│   ├── news.py          # NewsAPI + Brave Search
│   └── markets.py       # SEC EDGAR
├── dashboard/
│   └── app.py           # FastAPI dashboard
└── db/
    ├── __init__.py      # DB connection + helpers
    └── schema.sql       # SQLite schema
```

## Going Live

When you're ready to trade real money:

1. Verify paper trading results look good (check Brier score, P&L)
2. Set `PAPER_TRADE=false` in `.env`
3. Fund your Kalshi account
4. Restart the bot
5. Monitor closely via Telegram and dashboard

**Start small.** The default bankroll is $1,000. Adjust in the database if needed.
