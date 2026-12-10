"""CLOB WebSocket 实时盘口客户端、本地 L2 订单簿状态机与 JSONL 录制器。

为什么高频/套利必须学 WebSocket 而不是只用 REST 轮询？
1. REST 轮询（Polling）：每隔 1~2 秒拉一次全量盘口，延迟高、易触发限流，套利机会早被抢光。
2. WebSocket 推送（Streaming）：交易所只在盘口发生变化的毫秒级瞬间，把“增量变动（Delta）”推给你；
   你在本地内存里维护一份实时 L2 订单簿（LocalOrderBookStore），收到快照就全量替换，收到增量就局部修改。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import websockets

from polyarb.models import OrderBook, Side

CLOB_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


class JsonlRecorder:
    """将实时盘口快照与增量事件录制为 JSONL 文件，供 ReplayEngine 离线回放与策略复盘。"""

    def __init__(self, output_path: str | Path) -> None:
        self.output_path = Path(output_path)
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self._count = 0

    @property
    def event_count(self) -> int:
        return self._count

    def record_snapshot(self, book: OrderBook) -> None:
        record = {
            "type": "book_snapshot",
            "timestamp": book.timestamp.isoformat(),
            "token_id": book.token_id,
            "bids": [{"price": lv.price, "size": lv.size} for lv in book.bids],
            "asks": [{"price": lv.price, "size": lv.size} for lv in book.asks],
        }
        self._append(record)

    def record_price_change(
        self,
        token_id: str,
        side: Side,
        price: float,
        size: float,
        timestamp: datetime | None = None,
    ) -> None:
        record = {
            "type": "price_change",
            "timestamp": (timestamp or datetime.now(timezone.utc)).isoformat(),
            "token_id": token_id,
            "side": side.value,
            "price": price,
            "size": size,
        }
        self._append(record)

    def _append(self, payload: dict[str, Any]) -> None:
        with self.output_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._count += 1


class LocalOrderBookStore:
    """本地 L2 订单簿状态机：接收 Polymarket WS 消息并保持内存盘口实时同步。"""

    def __init__(self, recorder: JsonlRecorder | None = None) -> None:
        self.books: dict[str, OrderBook] = {}
        self.recorder = recorder
        self.updates_applied = 0

    def seed_books(self, initial_books: dict[str, OrderBook]) -> None:
        """用 REST 快照初始化本地订单簿（常见实战做法：先 REST 拉底稿，再接 WS 增量）。"""
        for tid, book in initial_books.items():
            self.books[tid] = book
            if self.recorder is not None:
                self.recorder.record_snapshot(book)

    def apply_ws_message(self, raw_message: str | dict[str, Any] | list[Any]) -> list[str]:
        """解析并应用单条 WS 原始消息，返回本次发生变动的 token_id 列表。"""
        if isinstance(raw_message, str):
            if raw_message.strip().upper() in {"PONG", "PING", ""}:
                return []
            try:
                parsed = json.loads(raw_message)
            except json.JSONDecodeError:
                return []
        else:
            parsed = raw_message

        events = parsed if isinstance(parsed, list) else [parsed]
        touched: list[str] = []

        for ev in events:
            if not isinstance(ev, dict):
                continue
            ev_type = str(ev.get("event_type") or ev.get("type") or "").lower()
            now = datetime.now(timezone.utc)

            if ev_type == "book":
                # 全量盘口快照事件
                tid = str(ev.get("asset_id") or ev.get("token_id") or "")
                if not tid:
                    continue
                book = OrderBook.from_raw_levels(
                    token_id=tid,
                    raw_bids=ev.get("bids") or ev.get("buys") or [],
                    raw_asks=ev.get("asks") or ev.get("sells") or [],
                    timestamp=now,
                )
                self.books[tid] = book
                self.updates_applied += 1
                touched.append(tid)
                if self.recorder is not None:
                    self.recorder.record_snapshot(book)

            elif ev_type == "price_change":
                # 增量挂单变动事件（兼容新版 price_changes 与旧版 changes 字段）
                changes = ev.get("price_changes") or ev.get("changes") or []
                default_tid = str(ev.get("asset_id") or "")
                for ch in changes:
                    if not isinstance(ch, dict):
                        continue
                    tid = str(ch.get("asset_id") or default_tid)
                    if not tid:
                        continue
                    side_raw = str(ch.get("side") or "").upper()
                    if side_raw not in {"BUY", "SELL"}:
                        continue
                    try:
                        price = float(ch["price"])
                        size = float(ch["size"])
                    except (KeyError, TypeError, ValueError):
                        continue

                    if tid not in self.books:
                        self.books[tid] = OrderBook(token_id=tid, timestamp=now)
                    side = Side(side_raw)
                    self.books[tid].apply_delta(side=side, price=price, size=size, timestamp=now)
                    self.updates_applied += 1
                    touched.append(tid)
                    if self.recorder is not None:
                        self.recorder.record_price_change(
                            token_id=tid,
                            side=side,
                            price=price,
                            size=size,
                            timestamp=now,
                        )

        return list(dict.fromkeys(touched))


class ClobWsClient:
    """Polymarket CLOB Market Channel WebSocket 订阅客户端。"""

    def __init__(
        self,
        ws_url: str = CLOB_WS_URL,
        ping_interval_seconds: float = 10.0,
    ) -> None:
        self.ws_url = ws_url
        self.ping_interval_seconds = ping_interval_seconds

    async def stream(
        self,
        token_ids: list[str],
        store: LocalOrderBookStore,
        on_update: Callable[[list[str], dict[str, OrderBook]], None] | None = None,
        duration_seconds: float | None = 30.0,
    ) -> None:
        """连接 WebSocket，订阅指定 token_ids 的盘口推送并实时更新 LocalOrderBookStore。"""
        unique_ids = list(dict.fromkeys(token_ids))
        if not unique_ids:
            return

        subscribe_payload = json.dumps({"assets_ids": unique_ids, "type": "market"})
        deadline = (
            asyncio.get_running_loop().time() + duration_seconds
            if duration_seconds is not None and duration_seconds > 0
            else None
        )

        async with websockets.connect(self.ws_url, ping_interval=None) as ws:
            await ws.send(subscribe_payload)

            async def _heartbeat() -> None:
                while True:
                    await asyncio.sleep(self.ping_interval_seconds)
                    try:
                        await ws.send("PING")
                    except Exception:
                        break

            hb_task = asyncio.create_task(_heartbeat())
            try:
                while True:
                    timeout = None
                    if deadline is not None:
                        remaining = deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            break
                        timeout = min(remaining, 1.0)
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                    except asyncio.TimeoutError:
                        continue

                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="ignore")
                    touched = store.apply_ws_message(raw)
                    if touched and on_update is not None:
                        on_update(touched, store.books)
            finally:
                hb_task.cancel()
                try:
                    await hb_task
                except asyncio.CancelledError:
                    pass
