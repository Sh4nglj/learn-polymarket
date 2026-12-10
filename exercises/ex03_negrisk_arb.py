"""练手第 03 关（对应第 04 课）：NegRisk 多选一互斥套利与非穷尽安全拦截。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex03

参考实现位置：
    src/polyarb/strategies/negrisk.py
"""

from __future__ import annotations


def solve_negrisk_top_arb(
    outcome_top_asks: list[tuple[float, float]],
    is_exhaustive: bool,
    gas_usd: float = 0.0,
) -> tuple[float, float]:
    """评估一个 N 选 1 NegRisk 事件在卖一档上的全买 YES 套利机会。

    输入：
    - outcome_top_asks: 每个子选项的卖一档 (best_ask_price, best_ask_size)
    - is_exhaustive:    这些选项是否严格穷尽所有可能结果（如包含 Other 兜底）
    - gas_usd:          固定链上 Gas 成本

    规则：
    1. 如果 is_exhaustive 为 False，为了防止“新增黑马归零陷阱”，直接拒单返回 (0.0, 0.0)！
    2. 选项数少于 2 个，返回 (0.0, 0.0)。
    3. 卖一总成本 sum_ask = sum(price)。若 sum_ask >= 1.0，无套利机会，返回 (0.0, 0.0)。
    4. 受木桶效应限制，卖一档同步最多可做 max_shares = min(size)。
    5. 净利润 = max_shares * (1.0 - sum_ask) - gas_usd；若 <= 0 返回 (0.0, 0.0)。
    """
    # TODO: 删除下面这行并实现逻辑
    raise NotImplementedError("请完成 solve_negrisk_top_arb")
