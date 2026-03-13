"""Step 3: Prediction Engine - ML + Claude AI probability estimation."""

import os
import json
import logging
import pickle
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
from anthropic import Anthropic

from prophet.db import execute, execute_insert

logger = logging.getLogger("prophet.predictor")

LESSONS_PATH = Path(__file__).parent.parent / "lessons.json"
MIN_EDGE = 0.05  # 5% minimum edge to proceed

# XGBoost model path
MODEL_PATH = Path(__file__).parent.parent / "model.pkl"


def _load_lessons() -> list[dict]:
    """Load postmortem lessons to inject into Claude prompts."""
    if LESSONS_PATH.exists():
        try:
            return json.loads(LESSONS_PATH.read_text())
        except (json.JSONDecodeError, OSError):
            return []
    return []


def _extract_features(dossier: dict) -> np.ndarray:
    """Extract quantitative features from research dossier for ML model."""
    market = dossier.get("market", {})

    yes_price = market.get("yes_price", 0.5)
    no_price = market.get("no_price", 0.5)
    volume = market.get("volume", 0)

    # Time to close in days
    close_time = market.get("close_time", "")
    try:
        close_dt = datetime.fromisoformat(close_time.replace("Z", "+00:00"))
        days_to_close = max((close_dt - datetime.now(timezone.utc)).total_seconds() / 86400, 0)
    except (ValueError, TypeError):
        days_to_close = 15  # default

    spread = abs(yes_price - no_price) if no_price else 0
    mid_price = (yes_price + (1 - no_price)) / 2 if no_price else yes_price

    # News sentiment proxy: count of articles and sources
    news = dossier.get("news", {}) or {}
    news_count = 0
    for source_data in news.values():
        if isinstance(source_data, dict):
            news_count += len(source_data.get("articles", source_data.get("results", [])))

    # Data richness
    sources_used = len(dossier.get("data_sources_used", []))

    features = np.array([
        yes_price,
        spread,
        volume,
        days_to_close,
        mid_price,
        news_count,
        sources_used,
        1.0 - abs(mid_price - 0.5) * 2,  # uncertainty
    ]).reshape(1, -1)

    return features


def _ml_predict(dossier: dict) -> float:
    """Run XGBoost model on quantitative signals.

    Returns probability estimate from ML model, or 0.5 if model not trained yet.
    """
    features = _extract_features(dossier)

    if MODEL_PATH.exists():
        try:
            with open(MODEL_PATH, "rb") as f:
                model = pickle.load(f)
            prediction = model.predict_proba(features)[0][1]
            return float(prediction)
        except Exception as e:
            logger.warning(f"ML model prediction failed: {e}")

    # Fallback: simple heuristic based on features
    # This gets replaced once we have enough training data
    yes_price = features[0][0]
    spread = features[0][1]
    uncertainty = features[0][7]

    # Naive: assume market is roughly efficient, small adjustment based on data
    return float(yes_price + (spread * 0.1))


async def _claude_predict(dossier: dict) -> dict:
    """Use Claude to synthesize qualitative research into probability estimate."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        logger.warning("ANTHROPIC_API_KEY not set, skipping Claude prediction")
        return {"probability": 0.5, "reasoning": "Claude unavailable", "confidence": "low"}

    client = Anthropic(api_key=api_key)
    lessons = _load_lessons()

    market = dossier.get("market", {})
    news = dossier.get("news", {})
    category_data = dossier.get("category_data", {})

    lessons_text = ""
    if lessons:
        recent_lessons = lessons[-10:]  # Last 10 lessons
        lessons_text = "\n\n## Lessons from Past Predictions\n"
        for lesson in recent_lessons:
            lessons_text += f"- {lesson.get('lesson', '')}\n"

    prompt = f"""You are an expert prediction market analyst. Your job is to estimate the TRUE probability of an event occurring, independent of the current market price.

## Market
- Title: {market.get('title', 'Unknown')}
- Category: {market.get('category', 'general')}
- Current YES price: {market.get('yes_price', 'N/A')} (market's implied probability)
- Close time: {market.get('close_time', 'N/A')}

## Research Data
### News Coverage
{json.dumps(news, indent=2, default=str)[:3000]}

### Category-Specific Data
{json.dumps(category_data, indent=2, default=str)[:3000]}

### Data Sources Used
{', '.join(dossier.get('data_sources_used', ['none']))}
{lessons_text}

## Your Task
1. Analyze all available data objectively
2. Consider base rates and reference classes
3. Account for known biases in prediction markets
4. Estimate the TRUE probability this event resolves YES

Respond in this exact JSON format:
{{
    "probability": 0.XX,
    "confidence": "high|medium|low",
    "reasoning": "2-3 sentence explanation of key factors",
    "key_signals": ["signal1", "signal2", "signal3"],
    "risks": ["risk1", "risk2"]
}}"""

    try:
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=1000,
            messages=[{"role": "user", "content": prompt}],
        )

        text = response.content[0].text.strip()

        # Extract JSON from response
        if "```json" in text:
            text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
            text = text.split("```")[1].split("```")[0].strip()

        result = json.loads(text)
        return result

    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse Claude response: {e}")
        return {"probability": 0.5, "reasoning": "Parse error", "confidence": "low"}
    except Exception as e:
        logger.error(f"Claude prediction error: {e}")
        return {"probability": 0.5, "reasoning": str(e), "confidence": "low"}


async def predict(dossier: dict) -> Optional[dict]:
    """Generate prediction combining ML and Claude AI.

    Returns prediction dict if edge > MIN_EDGE, else None.
    """
    market = dossier.get("market", {})
    ticker = market.get("ticker", "unknown")
    market_prob = market.get("yes_price", 0.5)

    # Run both prediction methods
    ml_score = _ml_predict(dossier)
    claude_result = await _claude_predict(dossier)
    claude_score = claude_result.get("probability", 0.5)

    # Combine: weighted average (Claude gets more weight due to qualitative analysis)
    confidence = claude_result.get("confidence", "low")
    if confidence == "high":
        claude_weight = 0.7
    elif confidence == "medium":
        claude_weight = 0.6
    else:
        claude_weight = 0.5

    our_probability = (claude_score * claude_weight) + (ml_score * (1 - claude_weight))
    our_probability = max(0.01, min(0.99, our_probability))  # Clamp

    edge = our_probability - market_prob
    abs_edge = abs(edge)

    logger.info(
        f"{ticker}: ML={ml_score:.3f}, Claude={claude_score:.3f}, "
        f"Combined={our_probability:.3f}, Market={market_prob:.3f}, Edge={edge:+.3f}"
    )

    # Log prediction to DB regardless of edge
    prediction_id = execute_insert(
        """INSERT INTO predictions
        (market_id, timestamp, our_probability, market_probability, edge,
         confidence, reasoning, ml_score, claude_score, data_sources)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            ticker,
            datetime.now(timezone.utc).isoformat(),
            our_probability,
            market_prob,
            edge,
            confidence,
            claude_result.get("reasoning", ""),
            ml_score,
            claude_score,
            json.dumps(dossier.get("data_sources_used", [])),
        ),
    )

    if abs_edge < MIN_EDGE:
        logger.info(f"{ticker}: Edge {abs_edge:.3f} < {MIN_EDGE}, skipping")
        return None

    return {
        "prediction_id": prediction_id,
        "ticker": ticker,
        "title": market.get("title", ""),
        "our_probability": our_probability,
        "market_probability": market_prob,
        "edge": edge,
        "side": "yes" if edge > 0 else "no",
        "confidence": confidence,
        "reasoning": claude_result.get("reasoning", ""),
        "key_signals": claude_result.get("key_signals", []),
        "risks": claude_result.get("risks", []),
        "ml_score": ml_score,
        "claude_score": claude_score,
        "data_sources": dossier.get("data_sources_used", []),
    }


async def predict_all(dossiers: list[dict]) -> list[dict]:
    """Run predictions for all research dossiers.

    Returns only predictions that pass the edge threshold.
    """
    import asyncio

    logger.info(f"Running predictions for {len(dossiers)} markets")

    # Run predictions sequentially to respect Claude API rate limits
    predictions = []
    for dossier in dossiers:
        try:
            result = await predict(dossier)
            if result is not None:
                predictions.append(result)
        except Exception as e:
            logger.error(f"Prediction failed: {e}")

    logger.info(f"Found {len(predictions)} tradeable opportunities")
    return predictions
