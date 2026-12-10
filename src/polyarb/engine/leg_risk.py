"""单腿成交风险（Leg Risk / Execution Risk）模拟器。

为什么“理论无风险套利”在实盘里依然会亏钱？
因为 Polymarket CLOB 的多笔订单【不是原子成交（Non-Atomic）】的！
当你同时发单“买 YES + 买 NO”时：
- YES 可能瞬间成交了；
- NO 却因为晚了 20ms 被别人抢先吃掉（价格上涨或撤单），没买到！
此时你手里只剩单边 YES 敞口（Naked Exposure），必须二选一：
1. unwind（平仓止损）：立刻把刚买到的 YES 卖回买盘，亏掉买卖价差（Spread）+ 额外滑点 + 双边手续费。
2. chase（追高补腿）：加价强行把没成交的 NO 买回来，原本的套利利润可能直接倒贴变亏损。

本模块通过单次与蒙特卡洛（Monte Carlo）仿真，让你直观量化单腿风险对期望收益的冲击。
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from polyarb.models import ArbOpportunity, OrderBook, Side


class LegRiskConfig(BaseModel):
    """单腿风险仿真参数。"""

    enabled: bool = True
    miss_prob_per_extra_leg: float = Field(
        default=0.15,
        ge=0.0,
        le=1.0,
        description="除第一条腿外，每增加一条腿被抢跑/失手的概率（腿越多，全部同时成交越难！）",
    )
    recovery_mode: Literal["unwind", "chase"] = Field(
        default="unwind",
        description="失手后的补救动作：unwind=把已成交腿平仓止损；chase=加价追单补齐未成交腿",
    )
    adverse_move_per_share: float = Field(
        default=0.025,
        ge=0.0,
        le=0.5,
        description="失手瞬间盘口向不利方向跳动的幅度（美元/份），如买盘撤退或卖盘抬价 2.5 美分",
    )
    seed: int | None = Field(default=42, description="随机种子，确保教学实验完全可复现")


@dataclass(frozen=True)
class LegRiskOutcome:
    """单次执行仿真结果。"""

    all_legs_filled: bool
    failed_leg_count: int
    recovery_action: str  # "none" / "unwind" / "chase"
    realized_pnl_usd: float
    ideal_pnl_usd: float
    note: str


@dataclass(frozen=True)
class MonteCarloSummary:
    """多次蒙特卡洛仿真汇总统计。"""

    trials: int
    success_rate: float           # 全部腿完整成交的比例
    expected_pnl_usd: float       # 考虑单腿风险后的真实平均收益（EV）
    ideal_pnl_usd: float          # 理想零滑点/零失手下的单次收益
    worst_pnl_usd: float          # 最坏一次盈亏
    best_pnl_usd: float           # 最好一次盈亏
    is_positive_ev: bool          # 扣掉单腿风险后，这笔套利是否还值得做


def simulate_leg_risk_execution(
    opportunity: ArbOpportunity,
    books: dict[str, OrderBook] | None = None,
    config: LegRiskConfig | None = None,
    rng: random.Random | None = None,
) -> LegRiskOutcome:
    """对单次套利机会进行一次带单腿风险的执行仿真。"""
    cfg = config or LegRiskConfig()
    if not cfg.enabled or cfg.miss_prob_per_extra_leg <= 0.0 or len(opportunity.legs) <= 1:
        return LegRiskOutcome(
            all_legs_filled=True,
            failed_leg_count=0,
            recovery_action="none",
            realized_pnl_usd=opportunity.net_profit_usd,
            ideal_pnl_usd=opportunity.net_profit_usd,
            note="所有腿按计划完整成交",
        )

    gen = rng or random.Random(cfg.seed)
    # 假设第一条腿先成交，其余 N-1 条腿各自独立面临被抢跑失手的概率
    filled_legs = [opportunity.legs[0]]
    missed_legs = []
    for leg in opportunity.legs[1:]:
        if gen.random() < cfg.miss_prob_per_extra_leg:
            missed_legs.append(leg)
        else:
            filled_legs.append(leg)

    if not missed_legs:
        return LegRiskOutcome(
            all_legs_filled=True,
            failed_leg_count=0,
            recovery_action="none",
            realized_pnl_usd=opportunity.net_profit_usd,
            ideal_pnl_usd=opportunity.net_profit_usd,
            note="运气不错，全部腿同步成交",
        )

    if cfg.recovery_mode == "chase":
        # 追单补腿：每条失手的腿被迫以更差价格成交（多付 adverse_move_per_share）
        extra_cost = sum(leg.shares * cfg.adverse_move_per_share for leg in missed_legs)
        realized = opportunity.net_profit_usd - extra_cost
        return LegRiskOutcome(
            all_legs_filled=False,
            failed_leg_count=len(missed_legs),
            recovery_action="chase",
            realized_pnl_usd=realized,
            ideal_pnl_usd=opportunity.net_profit_usd,
            note=f"{len(missed_legs)} 条腿失手，加价追单多花 ${extra_cost:.4f}",
        )

    # unwind（平仓止损）：把已成交的腿反向平回盘口
    unwind_loss = 0.0
    for leg in filled_legs:
        book = books.get(leg.token_id) if books else None
        # 如果能拿到当前盘口，平仓损失 = 买卖价差 + 冲击成本（adverse_move）
        spread = (book.spread if (book and book.spread is not None) else 0.01)
        if leg.side == Side.BUY:
            # 刚在 vwap 买入，现在只能以更低的 bid - adverse_move 卖掉
            loss_per_share = max(spread, 0.005) + cfg.adverse_move_per_share
        else:
            loss_per_share = max(spread, 0.005) + cfg.adverse_move_per_share
        # 再加上双边手续费损失
        unwind_loss += leg.shares * loss_per_share + 2.0 * leg.fee_usd

    realized = -unwind_loss
    return LegRiskOutcome(
        all_legs_filled=False,
        failed_leg_count=len(missed_legs),
        recovery_action="unwind",
        realized_pnl_usd=realized,
        ideal_pnl_usd=opportunity.net_profit_usd,
        note=f"{len(missed_legs)} 条腿失手，将已成交 {len(filled_legs)} 条腿平仓止损，亏损 ${unwind_loss:.4f}",
    )


def run_leg_risk_monte_carlo(
    opportunity: ArbOpportunity,
    books: dict[str, OrderBook] | None = None,
    config: LegRiskConfig | None = None,
    trials: int = 500,
) -> MonteCarloSummary:
    """运行蒙特卡洛实验，评估单腿风险下的真实期望收益（Expected Value）。"""
    if trials <= 0:
        raise ValueError("trials 必须大于 0")
    cfg = config or LegRiskConfig()
    rng = random.Random(cfg.seed)

    pnls: list[float] = []
    successes = 0
    for _ in range(trials):
        outcome = simulate_leg_risk_execution(opportunity, books=books, config=cfg, rng=rng)
        pnls.append(outcome.realized_pnl_usd)
        if outcome.all_legs_filled:
            successes += 1

    avg_pnl = sum(pnls) / trials
    return MonteCarloSummary(
        trials=trials,
        success_rate=successes / trials,
        expected_pnl_usd=avg_pnl,
        ideal_pnl_usd=opportunity.net_profit_usd,
        worst_pnl_usd=min(pnls),
        best_pnl_usd=max(pnls),
        is_positive_ev=avg_pnl > 0.0,
    )
