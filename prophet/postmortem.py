"""Step 5: Postmortem System - Analyze resolved markets and improve over time."""

import os
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from anthropic import Anthropic

from prophet.db import execute, execute_insert

logger = logging.getLogger("prophet.postmortem")

LESSONS_PATH = Path(__file__).parent.parent / "lessons.json"


def _load_lessons() -> list[dict]:
    """Load existing lessons."""
    if LESSONS_PATH.exists():
        try:
            return json.loads(LESSONS_PATH.read_text())
        except (json.JSONDecodeError, OSError):
            return []
    return []


def _save_lessons(lessons: list[dict]):
    """Save lessons to file."""
    # Keep last 100 lessons
    lessons = lessons[-100:]
    LESSONS_PATH.write_text(json.dumps(lessons, indent=2, default=str))


def brier_score(predicted_prob: float, actual_outcome: int) -> float:
    """Calculate Brier score for a single prediction.

    Lower is better. 0 = perfect, 1 = worst possible.
    """
    return (predicted_prob - actual_outcome) ** 2


async def run_postmortem(
    market_id: str,
    actual_outcome: int,  # 1 for YES, 0 for NO
) -> Optional[dict]:
    """Run postmortem analysis on a resolved market.

    Args:
        market_id: The market ticker
        actual_outcome: 1 if resolved YES, 0 if resolved NO
    """
    # Get our prediction for this market
    predictions = execute(
        "SELECT * FROM predictions WHERE market_id = ? ORDER BY timestamp DESC LIMIT 1",
        (market_id,),
    )
    if not predictions:
        logger.info(f"No prediction found for {market_id}, skipping postmortem")
        return None

    pred = predictions[0]
    our_prob = pred["our_probability"]

    # Get trade if any
    trades = execute(
        "SELECT * FROM trades WHERE market_id = ? ORDER BY timestamp DESC LIMIT 1",
        (market_id,),
    )
    trade = trades[0] if trades else None

    # Calculate P&L
    pnl = 0.0
    if trade:
        if trade["side"] == "yes" and actual_outcome == 1:
            pnl = trade["quantity"] * (1 - trade["price"])
        elif trade["side"] == "yes" and actual_outcome == 0:
            pnl = -trade["cost"]
        elif trade["side"] == "no" and actual_outcome == 0:
            pnl = trade["quantity"] * (1 - trade["price"])
        elif trade["side"] == "no" and actual_outcome == 1:
            pnl = -trade["cost"]

    # Calculate Brier score
    bs = brier_score(our_prob, actual_outcome)

    # Determine if we were correct
    was_correct = (
        (our_prob > 0.5 and actual_outcome == 1) or
        (our_prob < 0.5 and actual_outcome == 0)
    )

    result = {
        "market_id": market_id,
        "our_probability": our_prob,
        "market_probability": pred["market_probability"],
        "actual_outcome": actual_outcome,
        "was_correct": was_correct,
        "pnl": pnl,
        "brier_score": bs,
        "analysis": None,
        "lessons": None,
    }

    # Run Claude analysis for incorrect predictions
    if not was_correct:
        analysis = await _analyze_failure(pred, trade, actual_outcome)
        result["analysis"] = analysis.get("analysis", "")
        result["lessons"] = analysis.get("lesson", "")

        # Update lessons.json
        if analysis.get("lesson"):
            lessons = _load_lessons()
            lessons.append({
                "date": datetime.now(timezone.utc).isoformat(),
                "market_id": market_id,
                "lesson": analysis["lesson"],
                "category": analysis.get("category", "general"),
                "our_prob": our_prob,
                "actual": actual_outcome,
                "brier_score": bs,
            })
            _save_lessons(lessons)
    else:
        result["analysis"] = "Prediction was correct."
        result["lessons"] = "Confirmed approach worked."

    # Save to DB
    execute_insert(
        """INSERT INTO postmortems
        (market_id, prediction_id, trade_id, timestamp, outcome, our_probability,
         actual_outcome, pnl, analysis, lessons, brier_score)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            market_id,
            pred["id"],
            trade["id"] if trade else None,
            datetime.now(timezone.utc).isoformat(),
            "correct" if was_correct else "incorrect",
            our_prob,
            actual_outcome,
            pnl,
            json.dumps(result.get("analysis", "")),
            result.get("lessons", ""),
            bs,
        ),
    )

    # Update bankroll if there was a trade
    if trade and pnl != 0:
        current = execute("SELECT bankroll FROM risk_state WHERE id = 1")
        if current:
            new_bankroll = current[0]["bankroll"] + pnl
            execute("UPDATE risk_state SET bankroll = ? WHERE id = 1", (new_bankroll,))

    # Update daily stats
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    execute(
        """INSERT INTO daily_stats (date, total_trades, winning_trades, losing_trades, total_pnl, brier_score_avg)
        VALUES (?, 1, ?, ?, ?, ?)
        ON CONFLICT(date) DO UPDATE SET
            total_trades = total_trades + 1,
            winning_trades = winning_trades + ?,
            losing_trades = losing_trades + ?,
            total_pnl = total_pnl + ?,
            brier_score_avg = (brier_score_avg * total_trades + ?) / (total_trades + 1)""",
        (
            today,
            1 if was_correct else 0,
            0 if was_correct else 1,
            pnl,
            bs,
            1 if was_correct else 0,
            0 if was_correct else 1,
            pnl,
            bs,
        ),
    )

    logger.info(
        f"Postmortem {market_id}: {'✓' if was_correct else '✗'} "
        f"(prob={our_prob:.2f}, actual={actual_outcome}, PnL=${pnl:.2f}, Brier={bs:.4f})"
    )

    return result


async def _analyze_failure(pred, trade, actual_outcome: int) -> dict:
    """Use Claude to perform 5-point failure analysis."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return {"analysis": "Claude unavailable for analysis", "lesson": "", "category": "unknown"}

    client = Anthropic(api_key=api_key)

    prompt = f"""You are analyzing a failed prediction market bet. Perform a 5-point failure analysis.

## Failed Prediction
- Market: {pred['market_id']}
- Our probability estimate: {pred['our_probability']:.1%}
- Market probability at time: {pred['market_probability']:.1%}
- Actual outcome: {"YES" if actual_outcome == 1 else "NO"}
- Our confidence: {pred['confidence']}
- Our reasoning: {pred['reasoning']}
- ML score: {pred['ml_score']:.3f}
- Claude score: {pred['claude_score']:.3f}
- Data sources used: {pred['data_sources']}

## 5-Point Analysis Required
1. **Signal Failure**: Which data signal was most misleading?
2. **Bias Check**: What cognitive bias may have affected the analysis?
3. **Missing Data**: What information would have changed the prediction?
4. **Model Gap**: Was the ML or Claude component more wrong, and why?
5. **Process Fix**: What concrete change to the prediction process would help?

Respond in JSON:
{{
    "analysis": {{
        "signal_failure": "...",
        "bias_check": "...",
        "missing_data": "...",
        "model_gap": "...",
        "process_fix": "..."
    }},
    "lesson": "One-sentence actionable lesson for future predictions",
    "category": "weather|political|economic|geopolitical|general"
}}"""

    try:
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=1000,
            messages=[{"role": "user", "content": prompt}],
        )

        text = response.content[0].text.strip()
        if "```json" in text:
            text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
            text = text.split("```")[1].split("```")[0].strip()

        return json.loads(text)
    except Exception as e:
        logger.error(f"Postmortem analysis error: {e}")
        return {"analysis": str(e), "lesson": "", "category": "unknown"}


async def check_resolved_markets(client) -> list[dict]:
    """Check for markets that have resolved and run postmortems.

    Returns list of postmortem results.
    """
    # Get markets we have predictions for that might have resolved
    predictions = execute(
        """SELECT DISTINCT p.market_id
        FROM predictions p
        LEFT JOIN postmortems pm ON p.market_id = pm.market_id
        WHERE pm.id IS NULL"""
    )

    results = []
    for pred in predictions:
        market_id = pred["market_id"]
        try:
            market_data = await client.get_market(market_id)
            market = market_data.get("market", {})

            if market.get("status") == "settled":
                result_val = market.get("result", "")
                if result_val == "yes":
                    outcome = 1
                elif result_val == "no":
                    outcome = 0
                else:
                    continue

                result = await run_postmortem(market_id, outcome)
                if result:
                    results.append(result)
        except Exception as e:
            logger.debug(f"Could not check market {market_id}: {e}")

    if results:
        logger.info(f"Completed {len(results)} postmortems")

    return results


def get_brier_scores() -> dict:
    """Get aggregate Brier score statistics."""
    rows = execute(
        "SELECT brier_score, outcome FROM postmortems ORDER BY timestamp DESC"
    )

    if not rows:
        return {"count": 0, "avg_brier": None, "calibration": "insufficient_data"}

    scores = [r["brier_score"] for r in rows]
    correct = sum(1 for r in rows if r["outcome"] == "correct")

    return {
        "count": len(scores),
        "avg_brier": sum(scores) / len(scores),
        "best_brier": min(scores),
        "worst_brier": max(scores),
        "accuracy": correct / len(scores) if scores else 0,
        "calibration": "good" if sum(scores) / len(scores) < 0.2 else "needs_improvement",
    }


async def send_weekly_summary():
    """Send weekly performance summary via Telegram."""
    import aiohttp

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return

    brier = get_brier_scores()
    state = execute("SELECT * FROM risk_state WHERE id = 1")
    bankroll = state[0]["bankroll"] if state else 0

    recent_stats = execute(
        "SELECT * FROM daily_stats ORDER BY date DESC LIMIT 7"
    )

    total_pnl = sum(r["total_pnl"] for r in recent_stats)
    total_trades = sum(r["total_trades"] for r in recent_stats)
    wins = sum(r["winning_trades"] for r in recent_stats)

    message = f"""📊 WEEKLY PROPHET REPORT

💰 Bankroll: ${bankroll:.2f}
📈 Weekly P&L: ${total_pnl:+.2f}
🎯 Trades: {total_trades} ({wins}W / {total_trades - wins}L)
📐 Brier Score: {brier['avg_brier']:.4f if brier['avg_brier'] else 'N/A'}
🎯 Accuracy: {brier['accuracy']:.1%}
📊 Calibration: {brier['calibration']}

Recent lessons:"""

    lessons = _load_lessons()[-3:]
    for lesson in lessons:
        message += f"\n• {lesson['lesson']}"

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with aiohttp.ClientSession() as session:
            await session.post(url, json={
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "Markdown",
            })
    except Exception as e:
        logger.error(f"Weekly summary error: {e}")
