"""练手第 01 关（对应第 01~02 课）：订单簿排序与 L2 逐档吃单 VWAP 滑点计算。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex01

参考实现位置：
    src/polyarb/models.py, src/polyarb/engine/matcher.py
"""

from __future__ import annotations


def sort_orderbook_levels(
    raw_bids: list[tuple[float, float]],
    raw_asks: list[tuple[float, float]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """将乱序的 (price, size) 买卖盘档位正确排序，并过滤掉 size <= 0 的无效档位。

    规则：
    - bids（买盘）：按 price 从高到低排序（买一价排在第 0 个）。
    - asks（卖盘）：按 price 从低到高排序（卖一价排在第 0 个）。
    """
    # TODO: 删除下面这行并实现你的逻辑
    raise NotImplementedError("请完成 sort_orderbook_levels")


def compute_buy_vwap(
    asks: list[tuple[float, float]],
    shares: float,
) -> tuple[float, float, float]:
    """给定【已按价格升序排列】的卖盘 asks=[(price, size), ...]，模拟主动买入 shares 份。

    返回三元组 (filled_shares, vwap, slippage_per_share)：
    - filled_shares: 实际成交份数（若盘口总深度不足 shares，则最多只能买完所有挂单）
    - vwap: 成交量加权平均价 = 总花费 / filled_shares（若 filled_shares == 0 返回 0.0）
    - slippage_per_share: 相比卖一价的滑点 = vwap - asks[0][0]（若无成交返回 0.0）
    """
    # TODO: 删除下面这行并实现逐档吃单逻辑
    raise NotImplementedError("请完成 compute_buy_vwap")
