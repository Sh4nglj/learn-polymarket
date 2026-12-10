"""练手第 05 关（对应第 06 课）：单腿成交风险（Leg Risk）期望收益解析评估。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex05

参考实现位置：
    src/polyarb/engine/leg_risk.py
"""

from __future__ import annotations


def evaluate_leg_risk_ev(
    num_legs: int,
    miss_prob_per_extra_leg: float,
    profit_if_all_filled: float,
    loss_if_unwound: float,
) -> tuple[float, float, bool]:
    """解析计算多腿并发下单时的真实期望收益（Expected Value）。

    假设：
    - 第 1 条腿成交，其余 (num_legs - 1) 条腿各自独立以 miss_prob_per_extra_leg 的概率失手；
    - 全部腿成交的概率 P_success = (1 - miss_prob_per_extra_leg) ** (num_legs - 1)；
    - 只要有任意一条额外腿失手（概率 1 - P_success），就立刻平仓止损，亏损 loss_if_unwound（正数表示亏损额）。

    返回三元组 (success_prob, expected_pnl, should_trade)：
    - success_prob: 全部腿完整成交的概率
    - expected_pnl: P_success * profit_if_all_filled - (1 - P_success) * loss_if_unwound
    - should_trade: expected_pnl > 0
    """
    # TODO: 删除下面这行并实现公式
    raise NotImplementedError("请完成 evaluate_leg_risk_ev")
