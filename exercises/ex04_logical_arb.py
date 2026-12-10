"""练手第 04 关（对应第 05 课）：跨市场逻辑蕴含套利（A => B）。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex04

参考实现位置：
    src/polyarb/strategies/logical.py
"""

from __future__ import annotations


def detect_implication_violation(
    strict_no_ask: float,
    broad_yes_ask: float,
    shares: float = 100.0,
) -> dict[str, float | bool]:
    """检查蕴含关系 A => B（例如 BTC>120k => BTC>100k）是否存在超级复制套利。

    组合做法：同时买入 shares 份 YES(B) + shares 份 NO(A)。
    请返回字典：
    - "has_arb": bool，当组合单份总成本 < 1.0 时为 True
    - "cost_per_share": float，单份总买入成本 = broad_yes_ask + strict_no_ask
    - "min_profit_usd": float，最坏情况（保底拿回 $1/份）下的净利润（无套利时为 0.0）
    - "bonus_profit_usd": float，若落在中间区间（B发生且A未发生，拿回 $2/份）时的净利润（无套利时为 0.0）
    """
    # TODO: 删除下面这行并实现逻辑
    raise NotImplementedError("请完成 detect_implication_violation")
