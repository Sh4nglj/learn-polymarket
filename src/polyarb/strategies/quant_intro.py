"""
量化进阶入门：期望值（EV）、凯利公式（Kelly Criterion）与做市（Market Making）模拟器。

从“纯结构性无风险套利”迈向广义量化交易的两块敲门砖：
1. 仓位管理（Position Sizing / Kelly Criterion）：
   当你判断某事件真实概率 q = 65%，市场卖价 p = $0.55 时，这【不是】无风险套利，而是正期望（+EV）下注！
   全仓梭哈一次黑天鹅就归零；买太少复利增长慢。凯利公式给出了最大化长期对数财富增长率的理论最优仓位：
       f* = (q - p) / (1 - p)
   实盘中因为真实概率 q 存在估计误差，量化交易员通常使用“半凯利（0.5 * f*）”或“四分之一凯利（0.25 * f*）”。

2. 做市商（Market Maker）与逆向选择（Adverse Selection）：
   做市商同时在公允价下方挂买单（Bid）、上方挂卖单（Ask），赚取买卖价差（Spread）。
   但一旦突发新闻（如选举开票/伤病消息）导致真实概率跳变，知情交易者（Informed Trader）会在你撤单前
   把你挂偏的旧单子瞬间扫光——这就是做市最核心的敌人：逆向选择成本（Toxic Flow / Adverse Selection）。
"""

from __future__ import annotations

import random
from dataclasses import dataclass


# 二元事件合约的凯利仓位计算结果
@dataclass(frozen=True)
class KellyResult:
    true_prob: float               # 你估计的事件真实发生概率 q
    market_ask_price: float        # 市场当前卖一价 p
    ev_per_share: float            # 每份期望净利润 = q - p
    ev_roi: float                  # 单次期望收益率 = (q - p) / p
    full_kelly_fraction: float     # 全凯利仓位比例 f* = (q - p) / (1 - p)
    applied_fraction: float        # 按分数凯利（如 0.5x 半凯利）折算后的建议仓位比例
    recommended_stake_usd: float   # 建议投入资金（USDC）
    recommended_shares: float      # 建议买入份数（Shares）
    has_positive_edge: bool        # 是否存在正期望优势（q > p）


"""
计算二元预测市场合约的期望值（EV）与分数凯利最优仓位。

推导过程（只需中学概率与求导）：
买入一份价格为 p 的 YES，以概率 q 赢 (1 - p)、净赔率 b = (1 - p) / p，以概率 (1 - q) 亏 p。
套入经典凯利公式 f* = (b*q - (1-q)) / b = (q - p) / (1 - p)。
"""
def kelly_binary_bet(
    true_prob: float,
    market_ask_price: float,
    bankroll_usd: float,
    kelly_multiplier: float = 0.5,
    max_position_pct: float = 0.25,
) -> KellyResult:
    # 边界校验：市价必须在 (0, 1) 开区间内，避免 1 - p 除零或买在必输/必赢边界
    if not (0.0 < market_ask_price < 1.0):
        raise ValueError("market_ask_price 必须在 (0, 1) 之间")
    if not (0.0 <= true_prob <= 1.0):
        raise ValueError("true_prob 必须在 [0, 1] 之间")
    if bankroll_usd <= 0:
        raise ValueError("bankroll_usd 必须大于 0")
    if kelly_multiplier <= 0:
        raise ValueError("kelly_multiplier 必须大于 0")

    ev = true_prob - market_ask_price
    ev_roi = ev / market_ask_price

    # 期望值为负或零（q <= p）时没有优势，空仓观望
    if ev <= 0:
        return KellyResult(
            true_prob=true_prob,
            market_ask_price=market_ask_price,
            ev_per_share=ev,
            ev_roi=ev_roi,
            full_kelly_fraction=0.0,
            applied_fraction=0.0,
            recommended_stake_usd=0.0,
            recommended_shares=0.0,
            has_positive_edge=False,
        )

    # 乘以分数凯利折扣系数并用 max_position_pct 封顶保护
    full_kelly = (true_prob - market_ask_price) / (1.0 - market_ask_price)
    applied = min(full_kelly * kelly_multiplier, max_position_pct)
    stake = bankroll_usd * applied
    shares = stake / market_ask_price

    return KellyResult(
        true_prob=true_prob,
        market_ask_price=market_ask_price,
        ev_per_share=ev,
        ev_roi=ev_roi,
        full_kelly_fraction=full_kelly,
        applied_fraction=applied,
        recommended_stake_usd=stake,
        recommended_shares=shares,
        has_positive_edge=True,
    )


# 简化做市商仿真结果：拆解“点差毛利 - 逆向选择损失 + 库存漂移运气 = 真实盯市盈亏”
@dataclass(frozen=True)
class MarketMakingSimResult:
    steps: int
    noise_fills: int                     # 散户/噪声单成交次数（做市商盈利来源）
    informed_fills: int                  # 知情交易者扫单次数（逆向选择亏损来源）
    ending_inventory: float              # 期末剩余净库存（多空不平衡带来的方向性风险）
    final_fair_price: float              # 期末公允概率价格
    gross_spread_earned_usd: float       # 从噪声单赚到的买卖价差毛利润
    adverse_selection_loss_usd: float    # 因价格跳变被知情单打穿承受的逆向选择损失
    net_edge_usd: float                  # 纯做市交易边际 = 点差毛利 - 逆向选择损失（剥离库存运气）
    inventory_drift_pnl_usd: float       # 持仓库存随市场公允价波动带来的纯运气盈亏
    mark_to_market_pnl_usd: float        # 真实盯市总盈亏 = net_edge_usd + inventory_drift_pnl_usd


"""
运行极简做市仿真，直观演示：点差收益 vs 逆向选择（Adverse Selection）与库存风险。

每一步：
- 做市商围绕当前认知价 fair 挂买单 (fair - half_spread) 和卖单 (fair + half_spread)。
- 若来的是【噪声交易者】：50% 买、50% 卖，按你的挂单价成交，你稳赚 half_spread。
- 若来的是【知情交易者】：先一步知道真实概率跳变 ±news_jump_size，会在撤单前瞬间扫光旧挂单，随后公允价更新。
"""
def simulate_naive_market_maker(
    initial_fair_prob: float = 0.50,
    half_spread: float = 0.02,
    order_size: float = 10.0,
    informed_flow_prob: float = 0.12,
    news_jump_size: float = 0.08,
    steps: int = 200,
    seed: int = 42,
) -> MarketMakingSimResult:
    rng = random.Random(seed)
    fair = initial_fair_prob
    cash = 0.0
    inventory = 0.0
    noise_fills = 0
    informed_fills = 0
    gross_spread_earned = 0.0
    adverse_loss = 0.0

    for _ in range(steps):
        bid = max(0.01, fair - half_spread)
        ask = min(0.99, fair + half_spread)

        if rng.random() < informed_flow_prob:
            # 知情交易者登场：公允价值先跳变，你的旧挂单来不及撤而被瞬间打穿
            direction = 1 if rng.random() < 0.5 else -1
            new_fair = min(0.98, max(0.02, fair + direction * news_jump_size))
            if new_fair > ask:
                # 真实价值涨破你的卖单 -> 对方按 ask 买走你的货
                cash += ask * order_size
                inventory -= order_size
                adverse_loss += (new_fair - ask) * order_size
                informed_fills += 1
            elif new_fair < bid:
                # 真实价值跌破你的买单 -> 对方按 bid 砸给你接盘
                cash -= bid * order_size
                inventory += order_size
                adverse_loss += (bid - new_fair) * order_size
                informed_fills += 1
            fair = new_fair
        else:
            # 普通噪声交易者：随机撞到你的买盘或卖盘，让你赚到半个价差
            if rng.random() < 0.5:
                # 对方卖给你（撞到 bid）
                cash -= bid * order_size
                inventory += order_size
                gross_spread_earned += (fair - bid) * order_size
            else:
                # 对方找你买（撞到 ask）
                cash += ask * order_size
                inventory -= order_size
                gross_spread_earned += (ask - fair) * order_size
            noise_fills += 1

    """
    盯市总盈亏（Mark-to-Market PnL）= 现金变化 + 期末库存按当前公允价估值。
    其中纯交易边际 = 点差毛利 - 逆向选择损失，库存漂移则是未对冲库存随市场涨跌的运气盈亏。
    """
    mtm_pnl = cash + inventory * fair
    net_edge = gross_spread_earned - adverse_loss
    inventory_drift = mtm_pnl - net_edge

    return MarketMakingSimResult(
        steps=steps,
        noise_fills=noise_fills,
        informed_fills=informed_fills,
        ending_inventory=inventory,
        final_fair_price=fair,
        gross_spread_earned_usd=gross_spread_earned,
        adverse_selection_loss_usd=adverse_loss,
        net_edge_usd=net_edge,
        inventory_drift_pnl_usd=inventory_drift,
        mark_to_market_pnl_usd=mtm_pnl,
    )
