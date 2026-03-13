"""FastAPI dashboard for Prophet bot monitoring."""

import json
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from prophet.db import execute
from prophet.risk import _get_risk_state
from prophet.postmortem import get_brier_scores

app = FastAPI(title="Prophet Dashboard", version="1.0.0")


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    """Main dashboard page."""
    state = _get_risk_state()
    brier = get_brier_scores()

    recent_trades = execute(
        "SELECT t.*, p.our_probability, p.reasoning FROM trades t "
        "LEFT JOIN predictions p ON t.prediction_id = p.id "
        "ORDER BY t.timestamp DESC LIMIT 20"
    )

    recent_postmortems = execute(
        "SELECT * FROM postmortems ORDER BY timestamp DESC LIMIT 10"
    )

    positions = execute(
        "SELECT t.market_id, t.side, t.quantity, t.price, t.cost, m.title "
        "FROM trades t "
        "JOIN markets m ON t.market_id = m.id "
        "WHERE t.status IN ('filled', 'paper') "
        "AND t.market_id NOT IN (SELECT market_id FROM postmortems) "
        "ORDER BY t.timestamp DESC"
    )

    daily_stats = execute(
        "SELECT * FROM daily_stats ORDER BY date DESC LIMIT 30"
    )

    trades_html = ""
    for t in recent_trades:
        paper = "🧪" if t["paper_trade"] else "💰"
        trades_html += f"""
        <tr>
            <td>{paper} {t['timestamp'][:16]}</td>
            <td>{t['market_id']}</td>
            <td class="{'text-green' if t['side']=='yes' else 'text-red'}">{t['side'].upper()}</td>
            <td>{t['quantity']}</td>
            <td>{t['price']:.0%}</td>
            <td>${t['cost']:.2f}</td>
            <td>{t['our_probability']:.1%}</td>
        </tr>"""

    positions_html = ""
    for p in positions:
        positions_html += f"""
        <tr>
            <td>{p['title'] or p['market_id']}</td>
            <td>{p['side'].upper()}</td>
            <td>{p['quantity']}</td>
            <td>{p['price']:.0%}</td>
            <td>${p['cost']:.2f}</td>
        </tr>"""

    postmortems_html = ""
    for pm in recent_postmortems:
        icon = "✅" if pm["outcome"] == "correct" else "❌"
        postmortems_html += f"""
        <tr>
            <td>{icon} {pm['timestamp'][:16]}</td>
            <td>{pm['market_id']}</td>
            <td>{pm['our_probability']:.1%}</td>
            <td>{'YES' if pm['actual_outcome'] else 'NO'}</td>
            <td>${pm['pnl']:+.2f}</td>
            <td>{pm['brier_score']:.4f}</td>
        </tr>"""

    pnl_data = json.dumps([
        {"date": s["date"], "pnl": s["total_pnl"]} for s in reversed(daily_stats)
    ])

    html = f"""<!DOCTYPE html>
<html>
<head>
    <title>Prophet Dashboard</title>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
               background: #0a0a0a; color: #e0e0e0; padding: 20px; }}
        .container {{ max-width: 1200px; margin: 0 auto; }}
        h1 {{ color: #00ff88; margin-bottom: 20px; font-size: 24px; }}
        h2 {{ color: #888; margin: 20px 0 10px; font-size: 16px; text-transform: uppercase; letter-spacing: 1px; }}
        .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 15px; margin-bottom: 30px; }}
        .stat {{ background: #1a1a1a; border-radius: 8px; padding: 15px; border: 1px solid #333; }}
        .stat-label {{ color: #888; font-size: 12px; text-transform: uppercase; }}
        .stat-value {{ font-size: 24px; font-weight: bold; margin-top: 5px; }}
        .text-green {{ color: #00ff88; }}
        .text-red {{ color: #ff4444; }}
        .text-yellow {{ color: #ffaa00; }}
        table {{ width: 100%; border-collapse: collapse; background: #1a1a1a; border-radius: 8px; overflow: hidden; margin-bottom: 20px; }}
        th, td {{ padding: 10px 12px; text-align: left; border-bottom: 1px solid #333; font-size: 13px; }}
        th {{ background: #222; color: #888; text-transform: uppercase; font-size: 11px; }}
        .paused {{ background: #441111; border: 1px solid #ff4444; border-radius: 8px; padding: 15px; margin-bottom: 20px; }}
        .active {{ background: #114411; border: 1px solid #00ff88; border-radius: 8px; padding: 15px; margin-bottom: 20px; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>⚡ Prophet Dashboard</h1>

        <div class="{'paused' if state['trading_paused'] else 'active'}">
            {'⛔ TRADING PAUSED: ' + (state['pause_reason'] or 'Unknown') if state['trading_paused'] else '✅ Trading Active'}
        </div>

        <div class="stats">
            <div class="stat">
                <div class="stat-label">Bankroll</div>
                <div class="stat-value">${state['bankroll']:.2f}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Daily P&L</div>
                <div class="stat-value {'text-green' if state['daily_pnl'] >= 0 else 'text-red'}">${state['daily_pnl']:+.2f}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Brier Score</div>
                <div class="stat-value">{f"{brier['avg_brier']:.4f}" if brier['avg_brier'] else 'N/A'}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Accuracy</div>
                <div class="stat-value">{f"{brier['accuracy']:.1%}" if brier['count'] > 0 else 'N/A'}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Total Resolved</div>
                <div class="stat-value">{brier['count']}</div>
            </div>
            <div class="stat">
                <div class="stat-label">Calibration</div>
                <div class="stat-value">{brier['calibration']}</div>
            </div>
        </div>

        <h2>Open Positions</h2>
        <table>
            <tr><th>Market</th><th>Side</th><th>Qty</th><th>Price</th><th>Cost</th></tr>
            {positions_html or '<tr><td colspan="5" style="text-align:center;color:#666">No open positions</td></tr>'}
        </table>

        <h2>Recent Trades</h2>
        <table>
            <tr><th>Time</th><th>Market</th><th>Side</th><th>Qty</th><th>Price</th><th>Cost</th><th>Our Prob</th></tr>
            {trades_html or '<tr><td colspan="7" style="text-align:center;color:#666">No trades yet</td></tr>'}
        </table>

        <h2>Recent Postmortems</h2>
        <table>
            <tr><th>Time</th><th>Market</th><th>Our Prob</th><th>Actual</th><th>P&L</th><th>Brier</th></tr>
            {postmortems_html or '<tr><td colspan="6" style="text-align:center;color:#666">No postmortems yet</td></tr>'}
        </table>
    </div>

    <script>
        // Auto-refresh every 60 seconds
        setTimeout(() => location.reload(), 60000);
    </script>
</body>
</html>"""

    return HTMLResponse(content=html)


@app.get("/api/status")
async def api_status():
    """API endpoint for bot status."""
    state = _get_risk_state()
    brier = get_brier_scores()
    return {
        "status": "paused" if state["trading_paused"] else "active",
        "bankroll": state["bankroll"],
        "daily_pnl": state["daily_pnl"],
        "brier_scores": brier,
        "pause_reason": state["pause_reason"],
    }


@app.get("/api/trades")
async def api_trades(limit: int = 50):
    """API endpoint for recent trades."""
    trades = execute(
        "SELECT * FROM trades ORDER BY timestamp DESC LIMIT ?", (limit,)
    )
    return [dict(t) for t in trades]


@app.get("/api/predictions")
async def api_predictions(limit: int = 50):
    """API endpoint for recent predictions."""
    preds = execute(
        "SELECT * FROM predictions ORDER BY timestamp DESC LIMIT ?", (limit,)
    )
    return [dict(p) for p in preds]


@app.get("/api/postmortems")
async def api_postmortems(limit: int = 50):
    """API endpoint for postmortems."""
    pms = execute(
        "SELECT * FROM postmortems ORDER BY timestamp DESC LIMIT ?", (limit,)
    )
    return [dict(pm) for pm in pms]


@app.post("/api/pause")
async def api_pause():
    """Pause trading via API."""
    from prophet.risk import pause_trading
    pause_trading("Paused via dashboard API")
    return {"status": "paused"}


@app.post("/api/resume")
async def api_resume():
    """Resume trading via API."""
    from prophet.risk import resume_trading
    resume_trading()
    return {"status": "active"}
