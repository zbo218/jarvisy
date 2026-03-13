"""Prophet - Autonomous AI Prediction Market Trading Bot.

Entry point and scheduler. Runs the 5-step pipeline every 15 minutes.
"""

import asyncio
import logging
import os
import sys
import signal
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv

from prophet.db import init_db
from prophet.kalshi_client import KalshiClient
from prophet.scanner import scan_markets
from prophet.researcher import research_all_markets
from prophet.predictor import predict_all
from prophet.risk import execute_trade, send_telegram_alert, calculate_position_size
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

# Reduce noise from third-party libs
logging.getLogger("aiohttp").setLevel(logging.WARNING)
logging.getLogger("apscheduler").setLevel(logging.WARNING)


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

            trade = await execute_trade(client, prediction, position)
            await send_telegram_alert(trade)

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


async def poll_telegram(listener: TelegramListener):
    """Poll Telegram for commands."""
    try:
        await listener.poll()
    except Exception as e:
        logger.debug(f"Telegram poll error: {e}")


def main():
    """Main entry point."""
    logger.info("🔮 Prophet Trading Bot starting...")
    logger.info(f"Paper trading: {os.getenv('PAPER_TRADE', 'true')}")

    # Initialize database
    init_db()
    logger.info("Database initialized")

    # Create scheduler
    scheduler = AsyncIOScheduler()

    # Main pipeline: every 15 minutes
    scheduler.add_job(
        run_pipeline,
        trigger=IntervalTrigger(minutes=15),
        id="pipeline",
        name="Market Analysis Pipeline",
        max_instances=1,  # Don't overlap runs
        next_run_time=datetime.now(timezone.utc),  # Run immediately on start
    )

    # Telegram polling: every 10 seconds
    telegram = TelegramListener()
    scheduler.add_job(
        poll_telegram,
        trigger=IntervalTrigger(seconds=10),
        args=[telegram],
        id="telegram",
        name="Telegram Command Listener",
    )

    # Weekly summary: Sunday at 9 AM UTC
    scheduler.add_job(
        send_weekly_summary,
        trigger=CronTrigger(day_of_week="sun", hour=9),
        id="weekly_summary",
        name="Weekly Performance Summary",
    )

    scheduler.start()
    logger.info("Scheduler started. Pipeline runs every 15 minutes.")
    logger.info("Press Ctrl+C to stop.")

    # Run event loop
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Handle graceful shutdown
    def shutdown(sig, frame):
        logger.info("Shutting down...")
        scheduler.shutdown(wait=False)
        loop.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    try:
        loop.run_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        scheduler.shutdown(wait=False)
        loop.close()
        logger.info("Prophet stopped.")


if __name__ == "__main__":
    main()
