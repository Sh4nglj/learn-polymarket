"""练手第 06 关（对应第 06 课）：二元预测市场期望值（EV）与分数凯利仓位计算。

运行本关判题：
    uv run pytest exercises/test_exercises.py -k ex06

参考实现位置：
    src/polyarb/strategies/quant_intro.py
"""

from __future__ import annotations


def compute_fractional_kelly_stake(
    true_prob: float,
    market_ask: float,
    bankroll_usd: float,
    kelly_fraction: float = 0.5,
) -> tuple[float, float, float]:
    """计算二元事件合约的单份 EV、全凯利比例 f* 与建议下注金额（USDC）。

    公式：
    - ev_per_share = true_prob - market_ask
    - 若 ev_per_share <= 0：无正期望优势，不下注，返回 (ev_per_share, 0.0, 0.0)
    - 否则 full_kelly = (true_prob - market_ask) / (1.0 - market_ask)
    - stake_usd = bankroll_usd * full_kelly * kelly_fraction
    """
    # TODO: 删除下面这行并实现公式
    raise NotImplementedError("请完成 compute_fractional_kelly_stake")
