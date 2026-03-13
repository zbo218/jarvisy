"""Prophet - Autonomous AI Prediction Market Trading Bot.

Entry point. Runs the 5-step pipeline every 15 minutes.
"""

import asyncio
import logging
import os
import sys
import signal
from datetime import datetime, timezone

from dotenv import load_dotenv

from prophet.db import init_db
from prophet.kalshi_client import KalshiClient
from prophet.scanner import scan_markets
from prophet.researcher import research_all_markets
from prophet.predictor import predict_all
from prophet.risk import execute_trade, send_telegram_alert, calculate_position_size, _get_risk_state
from prophet.postmortem import check_resolved_markets, send_weekly_summary
from prophet.telegram_bot import TelegramListener

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("prophet.log"),
    ],
)
logger = logging.getLogger("prophet")

logging.getLogger("aiohttp").setLevel(logging.WARNING)

PIPELINE_INTERVAL = 15 * 60  # 15 minutes
TELEGRAM_INTERVAL = 10  # 10 seconds


TAKE_PROFIT_PCT = 0.50  # Sell when price moves 50%+ in our favor
STOP_LOSS_PCT = 0.40  # Sell when price moves 40% against us


async def check_take_profit(client: KalshiClient):
    """Check open positions and sell if price moved enough for profit or stop-loss."""
    from prophet.db import execute as db_execute, execute_insert

    trades = db_execute(
        """SELECT t.*, m.title FROM trades t
        JOIN markets m ON t.market_id = m.id
        WHERE t.market_id NOT IN (SELECT market_id FROM postmortems)
        AND t.status IN ('executed', 'resting', 'filled', 'paper')"""
    )

    if not trades:
        return

    for trade in trades:
        ticker = trade["market_id"]
        try:
            market_data = await client.get_market(ticker)
            market = market_data.get("market", {})
        except Exception:
            continue

        # Get current price
        if trade["side"] == "yes":
            current_bid = float(market.get("yes_bid_dollars") or 0)
            entry_price = trade["price"]
        else:
            current_bid = float(market.get("no_bid_dollars") or 0)
            entry_price = trade["price"]

        if current_bid <= 0 or entry_price <= 0:
            continue

        price_change = (current_bid - entry_price) / entry_price

        action = None
        if price_change >= TAKE_PROFIT_PCT:
            action = "TAKE PROFIT"
        elif price_change <= -STOP_LOSS_PCT:
            action = "STOP LOSS"

        if action:
            profit = (current_bid - entry_price) * trade["quantity"]
            logger.info(
                f"{action}: {ticker} entry={entry_price:.2f} now={current_bid:.2f} "
                f"change={price_change:+.0%} profit=${profit:+.2f}"
            )

            # Place sell order
            try:
                sell_side = "no" if trade["side"] == "yes" else "yes"
                sell_price = int(current_bid * 100)
                if sell_price > 0:
                    await client.place_order(
                        ticker=ticker,
                        side=sell_side,
                        yes_price=sell_price,
                        quantity=trade["quantity"],
                    )

                    # Send alert
                    import aiohttp
                    token = os.getenv("TELEGRAM_BOT_TOKEN")
                    chat_id = os.getenv("TELEGRAM_CHAT_ID")
                    if token and chat_id:
                        emoji = "💰" if action == "TAKE PROFIT" else "🛑"
                        msg = (
                            f"{emoji} {action}\n\n"
                            f"**{trade['title'] or ticker}**\n"
                            f"Entry: ${entry_price:.2f} → Now: ${current_bid:.2f} ({price_change:+.0%})\n"
                            f"Qty: {trade['quantity']}\n"
                            f"P&L: ${profit:+.2f}"
                        )
                        url = f"https://api.telegram.org/bot{token}/sendMessage"
                        async with aiohttp.ClientSession() as session:
                            await session.post(url, json={"chat_id": chat_id, "text": msg, "parse_mode": "Markdown"})

                    logger.info(f"Sell order placed for {ticker}")
            except Exception as e:
                logger.error(f"Failed to sell {ticker}: {e}")


async def run_pipeline():
    """Execute the full 5-step prediction pipeline."""
    start = datetime.now(timezone.utc)
    logger.info("=" * 60)
    logger.info(f"Pipeline starting at {start.isoformat()}")
    logger.info("=" * 60)

    client = KalshiClient()

    try:
        # Step 1: Scan markets
        logger.info("Step 1: Scanning markets...")
        shortlist = await scan_markets(client)
        if not shortlist:
            logger.info("No markets passed filters. Pipeline complete.")
            return

        # Step 2: Research (parallel)
        logger.info(f"Step 2: Researching {len(shortlist)} markets...")
        dossiers = await research_all_markets(shortlist)
        if not dossiers:
            logger.info("No research data collected. Pipeline complete.")
            return

        # Step 3: Predict
        logger.info(f"Step 3: Running predictions on {len(dossiers)} markets...")
        predictions = await predict_all(dossiers)
        if not predictions:
            logger.info("No predictions passed edge threshold. Pipeline complete.")
            return

        # Step 4: Risk + Execute
        logger.info(f"Step 4: Evaluating {len(predictions)} trade opportunities...")
        for prediction in predictions:
            position = calculate_position_size(prediction)

            if position["action"] == "skip":
                logger.info(f"Skipping {prediction['ticker']}: {position['reason']}")
                continue

            try:
                trade = await execute_trade(client, prediction, position)
                await send_telegram_alert(trade)
            except Exception as e:
                logger.error(f"Trade failed for {prediction['ticker']}: {e}")
                continue

        # Step 4b: Check existing positions for take-profit opportunities
        logger.info("Step 4b: Checking positions for take-profit...")
        await check_take_profit(client)

        # Step 5: Check resolved markets and run postmortems
        logger.info("Step 5: Checking for resolved markets...")
        postmortems = await check_resolved_markets(client)
        if postmortems:
            logger.info(f"Completed {len(postmortems)} postmortems")

    except Exception as e:
        logger.error(f"Pipeline error: {e}", exc_info=True)
    finally:
        await client.close()

    elapsed = (datetime.now(timezone.utc) - start).total_seconds()
    logger.info(f"Pipeline complete in {elapsed:.1f}s")


async def main():
    """Main async entry point."""
    logger.info("🔮 Prophet Trading Bot starting...")
    logger.info(f"Paper trading: {os.getenv('PAPER_TRADE', 'true')}")

    init_db()
    logger.info("Database initialized")

    telegram = TelegramListener()

    # Run first pipeline immediately
    logger.info("Running first pipeline cycle...")
    await run_pipeline()

    logger.info(f"First cycle done. Now looping: pipeline every 15 min, Telegram every 10s.")

    # Main loop
    last_pipeline = asyncio.get_event_loop().time()
    while True:
        try:
            # Poll Telegram
            await telegram.poll()

            # Check if it's time for another pipeline run
            now = asyncio.get_event_loop().time()
            if now - last_pipeline >= PIPELINE_INTERVAL:
                await run_pipeline()
                last_pipeline = now

            await asyncio.sleep(TELEGRAM_INTERVAL)

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Main loop error: {e}", exc_info=True)
            await asyncio.sleep(30)

    logger.info("Prophet stopped.")


if __name__ == "__main__":
    def shutdown(sig, frame):
        logger.info("Shutting down...")
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Prophet stopped.")
