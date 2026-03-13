"""Step 4: Risk Agent - Kelly Criterion sizing + trade execution + Telegram alerts."""

import os
import logging
import json
from datetime import datetime, timezone, date

from prophet.kalshi_client import KalshiClient
from prophet.db import execute, execute_insert

logger = logging.getLogger("prophet.risk")

# Risk parameters
KELLY_FRACTION = 0.25  # Quarter Kelly
MAX_SINGLE_BET_PCT = 0.05  # 5% of bankroll
MAX_DAILY_LOSS_PCT = 0.20  # 20% of bankroll
MAX_TOTAL_LOSS = 75.0  # Hard stop: pause if total losses exceed $75


def _get_risk_state() -> dict:
    """Get current risk state from DB."""
    rows = execute("SELECT * FROM risk_state WHERE id = 1")
    if rows:
        row = rows[0]
        return {
            "bankroll": row["bankroll"],
            "daily_pnl": row["daily_pnl"],
            "daily_loss_limit_hit": bool(row["daily_loss_limit_hit"]),
            "last_reset_date": row["last_reset_date"],
            "trading_paused": bool(row["trading_paused"]),
            "pause_reason": row["pause_reason"],
        }
    return {
        "bankroll": 1000.0,
        "daily_pnl": 0.0,
        "daily_loss_limit_hit": False,
        "last_reset_date": date.today().isoformat(),
        "trading_paused": False,
        "pause_reason": None,
    }


def _update_risk_state(**kwargs):
    """Update risk state in DB."""
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = tuple(kwargs.values())
    execute(f"UPDATE risk_state SET {sets} WHERE id = 1", vals)


def _reset_daily_if_needed():
    """Reset daily P&L if it's a new day."""
    state = _get_risk_state()
    today = date.today().isoformat()
    if state["last_reset_date"] != today:
        _update_risk_state(
            daily_pnl=0.0,
            daily_loss_limit_hit=0,
            last_reset_date=today,
        )
        # Don't reset trading_paused — that requires manual /stop or auto-resume
        if state["daily_loss_limit_hit"]:
            _update_risk_state(trading_paused=0, pause_reason=None)


def kelly_criterion(our_prob: float, market_prob: float, side: str) -> float:
    """Calculate Kelly Criterion bet fraction.

    Args:
        our_prob: Our estimated probability of YES
        market_prob: Market's implied probability (price)
        side: 'yes' or 'no'

    Returns:
        Fraction of bankroll to bet (before applying KELLY_FRACTION).
    """
    if side == "yes":
        p = our_prob
        b = (1 / market_prob) - 1  # Decimal odds - 1
    else:
        p = 1 - our_prob
        b = (1 / (1 - market_prob)) - 1

    if b <= 0:
        return 0.0

    # Kelly formula: f* = (bp - q) / b where q = 1 - p
    q = 1 - p
    kelly = (b * p - q) / b

    return max(0.0, kelly)


def calculate_position_size(prediction: dict) -> dict:
    """Calculate position size using fractional Kelly Criterion.

    Returns dict with bet details or None if no bet should be placed.
    """
    _reset_daily_if_needed()
    state = _get_risk_state()

    if state["trading_paused"]:
        logger.warning(f"Trading paused: {state['pause_reason']}")
        return {"action": "skip", "reason": f"Trading paused: {state['pause_reason']}"}

    if state["daily_loss_limit_hit"]:
        logger.warning("Daily loss limit hit, skipping")
        return {"action": "skip", "reason": "Daily loss limit reached"}

    bankroll = state["bankroll"]

    # Hard stop: if bankroll dropped $75+ from starting, shut it down
    starting_bankroll = 117.63
    if starting_bankroll - bankroll >= MAX_TOTAL_LOSS:
        _update_risk_state(trading_paused=1, pause_reason=f"Hard stop: lost ${starting_bankroll - bankroll:.2f} (limit: ${MAX_TOTAL_LOSS})")
        logger.error(f"HARD STOP: Total loss ${starting_bankroll - bankroll:.2f} exceeds ${MAX_TOTAL_LOSS} limit")
        return {"action": "skip", "reason": f"Hard stop: total loss exceeds ${MAX_TOTAL_LOSS}"}
    our_prob = prediction["our_probability"]
    market_prob = prediction["market_probability"]
    side = prediction["side"]

    # Kelly sizing
    full_kelly = kelly_criterion(our_prob, market_prob, side)
    fraction = full_kelly * KELLY_FRACTION

    if fraction <= 0:
        return {"action": "skip", "reason": "Kelly says no bet"}

    # Apply max single bet cap
    max_bet = bankroll * MAX_SINGLE_BET_PCT
    bet_amount = min(bankroll * fraction, max_bet)

    # Calculate price and quantity
    if side == "yes":
        price_cents = int(market_prob * 100)
    else:
        price_cents = int((1 - market_prob) * 100)

    price_cents = max(1, min(99, price_cents))
    quantity = max(1, int(bet_amount / (price_cents / 100)))

    # Check against daily loss limit
    potential_loss = quantity * (price_cents / 100)
    remaining_loss_budget = (bankroll * MAX_DAILY_LOSS_PCT) + state["daily_pnl"]
    if potential_loss > remaining_loss_budget and remaining_loss_budget > 0:
        quantity = max(1, int(remaining_loss_budget / (price_cents / 100)))

    cost = quantity * (price_cents / 100)

    return {
        "action": "trade",
        "side": side,
        "price_cents": price_cents,
        "quantity": quantity,
        "cost": cost,
        "kelly_fraction": fraction,
        "full_kelly": full_kelly,
        "bankroll": bankroll,
        "max_bet": max_bet,
    }


async def execute_trade(
    client: KalshiClient,
    prediction: dict,
    position: dict,
) -> dict:
    """Execute a trade on Kalshi and log it.

    Returns trade result dict.
    """
    ticker = prediction["ticker"]

    # Place order
    result = await client.place_order(
        ticker=ticker,
        side=position["side"],
        yes_price=position["price_cents"],
        quantity=position["quantity"],
    )

    order = result.get("order", {})
    status = "paper" if client.paper_trade else order.get("status", "pending")

    # Log trade to DB
    trade_id = execute_insert(
        """INSERT INTO trades
        (market_id, prediction_id, timestamp, side, price, quantity, cost, order_id, status, paper_trade)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            ticker,
            prediction["prediction_id"],
            datetime.now(timezone.utc).isoformat(),
            position["side"],
            position["price_cents"] / 100,
            position["quantity"],
            position["cost"],
            order.get("order_id", ""),
            status,
            1 if client.paper_trade else 0,
        ),
    )

    # Update daily P&L (as a pending cost)
    _update_risk_state(daily_pnl=_get_risk_state()["daily_pnl"] - position["cost"])

    # Check if daily loss limit hit
    state = _get_risk_state()
    if state["daily_pnl"] <= -(state["bankroll"] * MAX_DAILY_LOSS_PCT):
        _update_risk_state(daily_loss_limit_hit=1, trading_paused=1, pause_reason="Daily loss limit reached")
        logger.warning("Daily loss limit reached! Trading paused.")

    trade_result = {
        "trade_id": trade_id,
        "order_id": order.get("order_id", ""),
        "ticker": ticker,
        "title": prediction.get("title", ""),
        "side": position["side"],
        "price": position["price_cents"] / 100,
        "quantity": position["quantity"],
        "cost": position["cost"],
        "status": status,
        "our_probability": prediction["our_probability"],
        "market_probability": prediction["market_probability"],
        "edge": prediction["edge"],
        "reasoning": prediction.get("reasoning", ""),
        "kelly_fraction": position["kelly_fraction"],
        "paper_trade": client.paper_trade,
    }

    logger.info(
        f"{'[PAPER] ' if client.paper_trade else ''}Trade executed: "
        f"{position['side'].upper()} {position['quantity']}x {ticker} "
        f"@ {position['price_cents']}c (cost: ${position['cost']:.2f})"
    )

    return trade_result


async def send_telegram_alert(trade: dict):
    """Send trade alert via Telegram."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        logger.warning("Telegram not configured, skipping alert")
        return

    paper = "🧪 PAPER " if trade.get("paper_trade") else "💰 LIVE "
    emoji = "📈" if trade["side"] == "yes" else "📉"

    message = f"""{paper}TRADE ALERT {emoji}

**{trade['title']}**
Ticker: `{trade['ticker']}`

Side: **{trade['side'].upper()}**
Price: {trade['price']:.0%}
Quantity: {trade['quantity']} contracts
Cost: ${trade['cost']:.2f}

Our Probability: {trade['our_probability']:.1%}
Market Probability: {trade['market_probability']:.1%}
Edge: {trade['edge']:+.1%}
Kelly Fraction: {trade['kelly_fraction']:.3f}

**Reasoning:** {trade.get('reasoning', 'N/A')}

_Send /stop to pause all trading_"""

    import aiohttp
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "Markdown",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    logger.error(f"Telegram alert failed: {resp.status}")
                else:
                    logger.info("Telegram alert sent")
    except Exception as e:
        logger.error(f"Telegram error: {e}")


def pause_trading(reason: str = "Manual stop"):
    """Pause all trading (kill switch)."""
    _update_risk_state(trading_paused=1, pause_reason=reason)
    logger.warning(f"Trading PAUSED: {reason}")


def resume_trading():
    """Resume trading."""
    _update_risk_state(trading_paused=0, pause_reason=None, daily_loss_limit_hit=0)
    logger.info("Trading RESUMED")
