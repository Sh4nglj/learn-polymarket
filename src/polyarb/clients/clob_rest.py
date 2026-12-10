"""CLOB REST 只读客户端：获取 Polymarket 实时 L2 订单簿快照。

CLOB（Central Limit Order Book，中央限价订单簿）是 Polymarket 的核心撮合引擎。
注意一个真实的工程坑：
Polymarket `/book` 接口返回的 bids/asks 列表顺序未必按最优价排在索引 0，
我们的 `OrderBook.from_raw_levels` 会在解析时统一重排，确保 `bids[0]` 永远是最高买价、`asks[0]` 永远是最低卖价。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from polyarb.models import OrderBook

CLOB_REST_BASE_URL = "https://clob.polymarket.com"


class ClobRestClient:
    """CLOB REST 公开行情只读客户端。"""

    def __init__(
        self,
        base_url: str = CLOB_REST_BASE_URL,
        timeout: float = 15.0,
        proxy: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.proxy = proxy

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            proxy=self.proxy,
            headers={"User-Agent": "learn-polymarket/0.1 (educational-readonly)"},
        )

    async def fetch_orderbook(self, token_id: str) -> OrderBook:
        """获取单个 token_id 的 L2 订单簿快照。"""
        async with self._make_client() as client:
            resp = await client.get("/book", params={"token_id": token_id})
            resp.raise_for_status()
            data = resp.json()
        return _parse_clob_book_payload(token_id, data)

    async def fetch_orderbooks_batch(self, token_ids: list[str], chunk_size: int = 50) -> dict[str, OrderBook]:
        """批量拉取多个 token_id 的 L2 订单簿（使用 POST /books 降低请求次数与延迟）。"""
        books: dict[str, OrderBook] = {}
        unique_ids = list(dict.fromkeys(token_ids))
        if not unique_ids:
            return books

        async with self._make_client() as client:
            for start in range(0, len(unique_ids), chunk_size):
                chunk = unique_ids[start : start + chunk_size]
                body = [{"token_id": tid} for tid in chunk]
                resp = await client.post("/books", json=body)
                resp.raise_for_status()
                items = resp.json()
                for item in items:
                    tid = str(item.get("asset_id") or item.get("token_id") or "")
                    if tid:
                        books[tid] = _parse_clob_book_payload(tid, item)
        return books


def _parse_clob_book_payload(token_id: str, payload: dict[str, Any]) -> OrderBook:
    """将 CLOB `/book` 或 `/books` 响应条目解析为有序 OrderBook。"""
    ts = datetime.now(timezone.utc)
    raw_ts = payload.get("timestamp")
    if raw_ts is not None:
        try:
            # Polymarket timestamp 可能是毫秒或秒级 Unix 时间戳字符串
            val = float(raw_ts)
            if val > 1e12:
                val /= 1000.0
            ts = datetime.fromtimestamp(val, tz=timezone.utc)
        except (TypeError, ValueError):
            pass

    return OrderBook.from_raw_levels(
        token_id=token_id,
        raw_bids=payload.get("bids") or [],
        raw_asks=payload.get("asks") or [],
        timestamp=ts,
    )
