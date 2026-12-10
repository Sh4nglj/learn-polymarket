"""
练手第 07 关（对应第 02 课）：WebSocket 增量订单簿状态机（LocalOrderBookStore）。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex07

参考实现位置：
    src/polyarb/models.py (OrderBook.apply_delta)
    src/polyarb/clients/clob_ws.py (LocalOrderBookStore.apply_ws_message)
"""

from __future__ import annotations

from typing import Any


"""
极简本地 L2 订单簿状态机：维护多只代币的内存盘口，处理全量快照与增量更新。

数据结构约定：
    self.books[token_id] = {
        "bids": [(price, size), ...],  # 按 price 从高到低排序
        "asks": [(price, size), ...],  # 按 price 从低到高排序
    }
"""
class MiniOrderBookStore:
    def __init__(self) -> None:
        self.books: dict[str, dict[str, list[tuple[float, float]]]] = {}

    """
    对指定 token_id 应用单条盘口增量更新（Delta）。

    规则：
    1. 若 token_id 尚未出现在 self.books 中，先初始化为空盘口 {"bids": [], "asks": []}。
    2. side 大小写不敏感："BUY" 修改 bids，"SELL" 修改 asks；其他非法 side 直接忽略。
    3. 按浮点容差 1e-9 移除同一价位的旧档位：
       - 若 size > 0 且 0.0 <= price <= 1.0：插入 (price, size)；
       - 若 size <= 0：仅删档不插入（代表该价位挂单被吃光或撤单）。
    4. 更新后重新排序：bids 按价格降序、asks 按价格升序。
    """
    def apply_delta(self, token_id: str, side: str, price: float, size: float) -> None:
        # TODO: 删除下面这行并实现增量更新、删档与重排逻辑
        raise NotImplementedError("请完成 MiniOrderBookStore.apply_delta")

    """
    解析并应用一条 WebSocket 原始消息，返回本次发生变动的 token_id 列表（去重且保序）。

    需要兼容的消息形态：
    1. 字符串心跳/脏文本："PING"、"PONG"、空字符串或无法 json.loads 的文本 -> 直接返回 []。
    2. 单条 dict 或多条事件组成的 list[dict] -> 统一按事件列表逐条处理。
    3. event_type == "book"（全量快照）：
       - 读取 asset_id（或 token_id）、bids（或 buys）、asks（或 sells）；
       - 过滤掉 size <= 0 或 price 不在 [0, 1] 的脏档位，排序后整份覆盖 self.books[tid]。
    4. event_type == "price_change"（增量变更）：
       - 读取 price_changes（兼容旧版 changes）列表，逐条调用 self.apply_delta(...)。
    """
    def apply_ws_message(self, raw_message: str | dict[str, Any] | list[Any]) -> list[str]:
        # TODO: 删除下面这行并实现 WS 消息解析与状态机分发逻辑
        raise NotImplementedError("请完成 MiniOrderBookStore.apply_ws_message")
