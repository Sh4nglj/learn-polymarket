"""练手第 02 关（对应第 03 课）：单市场买齐套利（YES + NO < $1）最优份数求解。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex02

参考实现位置：
    src/polyarb/engine/matcher.py, src/polyarb/strategies/binary.py
"""

from __future__ import annotations


def solve_binary_long_arb(
    yes_asks: list[tuple[float, float]],
    no_asks: list[tuple[float, float]],
    gas_usd: float = 0.0,
) -> tuple[float, float]:
    """求解单市场买齐套利的最优份数 Q* 与扣除 Gas 后的最大保底净利润。

    输入：
    - yes_asks: 已按价格升序排列的 YES 卖盘 [(price, size), ...]
    - no_asks:  已按价格升序排列的 NO 卖盘 [(price, size), ...]
    - gas_usd:  单次套利链上 Merge 的固定 Gas 成本（USDC）

    返回 (optimal_shares, net_profit_usd)：
    - 用双指针同步推进 YES/NO 卖盘，只要当前两档价格之和 < 1.0 就吃下 min(rem_yes, rem_no)
    - 如果累计毛利润扣完 gas_usd 后 <= 0，则返回 (0.0, 0.0)
    """
    # TODO: 删除下面这行并实现双指针逐档推进算法
    raise NotImplementedError("请完成 solve_binary_long_arb")
