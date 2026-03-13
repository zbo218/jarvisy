"""Telegram bot for kill switch and status commands."""

import os
import logging

import aiohttp

from prophet.risk import pause_trading, resume_trading, _get_risk_state
from prophet.postmortem import get_brier_scores
from prophet.db import execute

logger = logging.getLogger("prophet.telegram")

TELEGRAM_API = "https://api.telegram.org/bot{token}"


class TelegramListener:
    """Polls Telegram for commands (kill switch, status)."""

    def __init__(self):
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
        self.last_update_id = 0

    async def poll(self):
        """Check for new Telegram commands."""
        if not self.token or not self.chat_id:
            return

        url = f"{TELEGRAM_API.format(token=self.token)}/getUpdates"
        params = {"offset": self.last_update_id + 1, "timeout": 0}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                    if resp.status != 200:
                        return
                    data = await resp.json()

            for update in data.get("result", []):
                self.last_update_id = update["update_id"]
                message = update.get("message", {})
                text = message.get("text", "").strip()
                from_chat = str(message.get("chat", {}).get("id", ""))

                # Only respond to authorized chat
                if from_chat != self.chat_id:
                    continue

                await self._handle_command(text)

        except Exception as e:
            logger.debug(f"Telegram poll error: {e}")

    async def _handle_command(self, text: str):
        """Handle incoming commands."""
        if text == "/stop":
            pause_trading("Manual stop via Telegram")
            await self._send("⛔ Trading PAUSED. Send /resume to restart.")

        elif text == "/resume":
            resume_trading()
            await self._send("✅ Trading RESUMED.")

        elif text == "/status":
            state = _get_risk_state()
            brier = get_brier_scores()

            recent_trades = execute(
                "SELECT * FROM trades ORDER BY timestamp DESC LIMIT 5"
            )

            status = f"""📊 Prophet Status

💰 Bankroll: ${state['bankroll']:.2f}
📉 Daily P&L: ${state['daily_pnl']:+.2f}
🔴 Paused: {'Yes - ' + (state['pause_reason'] or '') if state['trading_paused'] else 'No'}
📐 Brier: {brier['avg_brier']:.4f if brier['avg_brier'] else 'N/A'}

Recent trades:"""

            for t in recent_trades:
                status += f"\n• {t['side'].upper()} {t['market_id']} @ {t['price']:.0%}"

            await self._send(status)

        elif text == "/help":
            await self._send(
                "🤖 Prophet Commands:\n"
                "/stop - Pause all trading\n"
                "/resume - Resume trading\n"
                "/status - Show bot status\n"
                "/help - Show this message"
            )

    async def _send(self, text: str):
        """Send a message to the configured chat."""
        url = f"{TELEGRAM_API.format(token=self.token)}/sendMessage"
        try:
            async with aiohttp.ClientSession() as session:
                await session.post(url, json={
                    "chat_id": self.chat_id,
                    "text": text,
                })
        except Exception as e:
            logger.error(f"Telegram send error: {e}")
