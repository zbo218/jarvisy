"""Kalshi API client wrapper with RSA key authentication."""

import os
import time
import asyncio
import base64
import logging
from datetime import datetime, timezone
from typing import Optional
from pathlib import Path

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, utils

logger = logging.getLogger("prophet.kalshi")

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
DEMO_URL = "https://demo-api.kalshi.co/trade-api/v2"


class KalshiClient:
    """Async Kalshi API client with RSA signature auth."""

    def __init__(self):
        self.api_key_id = os.environ["KALSHI_API_KEY_ID"]
        self.private_key = self._load_private_key()
        self.paper_trade = os.getenv("PAPER_TRADE", "true").lower() == "true"
        self.base_url = DEMO_URL if self.paper_trade else BASE_URL
        self._session: Optional[aiohttp.ClientSession] = None

    def _load_private_key(self):
        """Load RSA private key from file path or env var."""
        # Try env var first (for Railway/cloud deployment)
        key_content = os.getenv("KALSHI_PRIVATE_KEY_CONTENT")
        if key_content:
            key_data = key_content.encode()
        else:
            key_path = os.environ["KALSHI_PRIVATE_KEY_PATH"]
            key_data = Path(key_path).read_bytes()
        return serialization.load_pem_private_key(key_data, password=None)

    def _sign_request(self, method: str, path: str, timestamp_ms: int) -> str:
        """Create RSA signature for Kalshi API auth."""
        message = f"{timestamp_ms}{method}{path}".encode()
        signature = self.private_key.sign(
            message,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            utils.Prehashed(hashes.SHA256()) if False else hashes.SHA256(),
        )
        return base64.b64encode(signature).decode()

    def _auth_headers(self, method: str, path: str) -> dict:
        """Generate authentication headers."""
        timestamp_ms = int(time.time() * 1000)
        signature = self._sign_request(method, path, timestamp_ms)
        return {
            "KALSHI-ACCESS-KEY": self.api_key_id,
            "KALSHI-ACCESS-SIGNATURE": signature,
            "KALSHI-ACCESS-TIMESTAMP": str(timestamp_ms),
            "Content-Type": "application/json",
        }

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _request(self, method: str, path: str, _retries: int = 0, **kwargs) -> dict:
        """Make authenticated request to Kalshi API."""
        url = f"{self.base_url}{path}"
        # Kalshi requires the full URL path (including /trade-api/v2) in the signature
        full_path = f"/trade-api/v2{path}"
        headers = self._auth_headers(method.upper(), full_path)
        session = await self._get_session()

        # Rate limit: pause between requests
        await asyncio.sleep(0.5)

        async with session.request(method, url, headers=headers, **kwargs) as resp:
            if resp.status == 429:
                if _retries >= 5:
                    logger.error("Rate limited too many times, giving up on this request")
                    return {}
                retry_after = int(resp.headers.get("Retry-After", "10"))
                logger.warning(f"Rate limited. Waiting {retry_after}s (retry {_retries + 1}/5)")
                await asyncio.sleep(retry_after)
                return await self._request(method, path, _retries=_retries + 1, **kwargs)
            if resp.status == 401:
                body = await resp.text()
                logger.error(f"Auth failed for {method} {path}: {body}")
            resp.raise_for_status()
            return await resp.json()

    async def get_markets(
        self,
        limit: int = 200,
        cursor: str = None,
        status: str = "open",
        min_close_ts: int = None,
        max_close_ts: int = None,
    ) -> dict:
        """Get active markets with pagination."""
        params = {"limit": limit, "status": status}
        if cursor:
            params["cursor"] = cursor
        if min_close_ts:
            params["min_close_ts"] = min_close_ts
        if max_close_ts:
            params["max_close_ts"] = max_close_ts

        return await self._request("GET", "/markets", params=params)

    async def get_market(self, ticker: str) -> dict:
        """Get a single market by ticker."""
        return await self._request("GET", f"/markets/{ticker}")

    async def get_orderbook(self, ticker: str) -> dict:
        """Get orderbook for a market."""
        return await self._request("GET", f"/markets/{ticker}/orderbook")

    async def get_trades(self, ticker: str, limit: int = 100) -> dict:
        """Get recent trades for a market."""
        return await self._request(
            "GET", f"/markets/{ticker}/trades", params={"limit": limit}
        )

    async def place_order(
        self,
        ticker: str,
        side: str,
        yes_price: int,
        quantity: int,
    ) -> dict:
        """Place an order on a market.

        Args:
            ticker: Market ticker
            side: 'yes' or 'no'
            yes_price: Price in cents (1-99)
            quantity: Number of contracts
        """
        if self.paper_trade:
            logger.info(
                f"[PAPER] Would place {side} order: {quantity}x {ticker} @ {yes_price}c"
            )
            return {
                "order": {
                    "order_id": f"paper_{int(time.time())}",
                    "ticker": ticker,
                    "side": side,
                    "yes_price": yes_price,
                    "quantity": quantity,
                    "status": "paper",
                }
            }

        payload = {
            "ticker": ticker,
            "action": "buy",
            "side": side,
            "type": "limit",
            "yes_price": yes_price,
            "count": quantity,
        }
        return await self._request("POST", "/portfolio/orders", json=payload)

    async def get_positions(self) -> dict:
        """Get current portfolio positions."""
        return await self._request("GET", "/portfolio/positions")

    async def get_balance(self) -> dict:
        """Get account balance."""
        return await self._request("GET", "/portfolio/balance")

    async def get_fills(self, ticker: str = None, limit: int = 100) -> dict:
        """Get order fills."""
        params = {"limit": limit}
        if ticker:
            params["ticker"] = ticker
        return await self._request("GET", "/portfolio/fills", params=params)
