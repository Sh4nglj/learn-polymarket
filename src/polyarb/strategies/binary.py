"""
单市场无风险套利（Binary Complete-Set Arbitrage）。

核心公式（二元市场恒等式）：
    1 YES + 1 NO ≡ $1.00 USDC（无论最终结果是 YES 还是 NO，两者合计永远值 $1）

两种方向：
1. 买齐套利（Long Complete-Set / Buy Both）：
   当 ask(YES) + ask(NO) < $1.00（扣除滑点、手续费与 Gas 后仍小于 $1）时，
   同时买入等份 YES 与 NO。到期必拿 $1，或直接在 Polygon 链上通过 CTF Merge 提前换回 $1 USDC。
2. 铸造拆卖套利（Short Complete-Set / Split & Sell）：
   当 bid(YES) + bid(NO) > $1.00（扣除滑点、手续费与 Gas 后仍大于 $1）时，
   用 $1.00 USDC 在 CTF 合约 Split（铸造）成 1 YES + 1 NO，立即分别砸向 YES 和 NO 的买盘即时落袋。
"""

from __future__ import annotations

from datetime import datetime, timezone

from polyarb.engine.fees import FeeModel, annualize_return
from polyarb.engine.matcher import (
    max_profitable_shares_for_buy_bundle,
    max_profitable_shares_for_sell_bundle,
)
from polyarb.models import ArbOpportunity, BinaryMarket, OrderBook, Side, TradeLeg


# 计算距离市场到期结算还有多少天（1 天 = 86400 秒）；无截止时间或已过期返回 None
def _days_until(end_date: datetime | None, now: datetime) -> float | None:
    if end_date is None:
        return None
    delta = (end_date - now).total_seconds() / 86400.0
    return max(delta, 0.0) if delta > 0 else None


# 检测单个二元市场的【买齐套利（YES + NO < $1）】
def detect_binary_long_arb(
    market: BinaryMarket,
    yes_book: OrderBook,
    no_book: OrderBook,
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    min_edge_per_share: float = 0.0,
    now: datetime | None = None,
) -> ArbOpportunity | None:
    # 任意一侧没有挂卖单就无法买齐
    if yes_book.best_ask is None or no_book.best_ask is None:
        return None

    fees = fee_model or FeeModel()
    ts = now or datetime.now(timezone.utc)
    # 仅看卖一价算出的“理想毛利”（用于对比真实 L2 滑点损耗）
    naive_edge = 1.0 - (yes_book.best_ask + no_book.best_ask)

    # 在 YES 与 NO 卖盘上求解净利润最大的最优份数 Q*
    shares, fills = max_profitable_shares_for_buy_bundle(
        books=[yes_book, no_book],
        target_payout_per_share=1.0,
        fee_model=fees,
        min_edge_per_share=min_edge_per_share,
    )
    if shares <= 0 or len(fills) != 2:
        return None

    yes_fill, no_fill = fills
    total_fee = yes_fill.fee_usd + no_fill.fee_usd
    gas_usd = fees.gas_usd_per_arb
    # 占用本金 = 买 YES + 买 NO + 手续费 + 链上 Merge Gas 费；保底回款 = shares * $1.00
    capital_required = yes_fill.total_notional_usd + no_fill.total_notional_usd + total_fee + gas_usd
    guaranteed_payout = shares * 1.0
    net_profit = guaranteed_payout - capital_required
    if net_profit < min_profit_usd:
        return None

    roi = net_profit / capital_required
    days = _days_until(market.end_date, ts)
    apy = annualize_return(roi, days) if days is not None else None

    warnings: list[str] = []
    if shares < 20:
        warnings.append(f"盘口深度较薄（最优可做仅 {shares:.1f} 份），实盘极易被抢跑。")
    if yes_fill.levels_consumed > 1 or no_fill.levels_consumed > 1:
        warnings.append(
            f"已穿透多档订单簿（YES {yes_fill.levels_consumed} 档 / NO {no_fill.levels_consumed} 档），实际收益已按 VWAP 滑点折算。"
        )

    legs = [
        TradeLeg(
            token_id=market.yes_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=market.market_id,
            outcome_label="YES",
            top_price=yes_fill.top_price,
            vwap_price=yes_fill.vwap,
            fee_usd=yes_fill.fee_usd,
        ),
        TradeLeg(
            token_id=market.no_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=market.market_id,
            outcome_label="NO",
            top_price=no_fill.top_price,
            vwap_price=no_fill.vwap,
            fee_usd=no_fill.fee_usd,
        ),
    ]

    return ArbOpportunity(
        strategy="binary_long",
        title=market.question,
        legs=legs,
        shares=shares,
        capital_required_usd=capital_required,
        guaranteed_payout_usd=guaranteed_payout,
        total_fee_usd=total_fee,
        gas_usd=gas_usd,
        net_profit_usd=net_profit,
        roi=roi,
        naive_top_profit_per_share=naive_edge,
        days_to_resolution=days,
        annualized_apy=apy,
        can_instant_merge=True,
        warnings=warnings,
        timestamp=ts,
    )


# 检测单个二元市场的【铸造拆卖套利（bid(YES) + bid(NO) > $1）】
def detect_binary_short_split_arb(
    market: BinaryMarket,
    yes_book: OrderBook,
    no_book: OrderBook,
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    min_edge_per_share: float = 0.0,
    now: datetime | None = None,
) -> ArbOpportunity | None:
    # 两边买盘都有人接盘才能拆卖
    if yes_book.best_bid is None or no_book.best_bid is None:
        return None

    fees = fee_model or FeeModel()
    ts = now or datetime.now(timezone.utc)
    naive_edge = (yes_book.best_bid + no_book.best_bid) - 1.0

    # 使用卖出撮合器：比较“拆卖总回款 - 手续费”是否大于 $1.00 铸造成本
    shares, fills = max_profitable_shares_for_sell_bundle(
        books=[yes_book, no_book],
        mint_cost_per_share=1.0,
        fee_model=fees,
        min_edge_per_share=min_edge_per_share,
    )
    if shares <= 0 or len(fills) != 2:
        return None

    yes_fill, no_fill = fills
    total_fee = yes_fill.fee_usd + no_fill.fee_usd
    gas_usd = fees.gas_usd_per_arb
    # 铸造 shares 套完整合约需要本金 shares * $1.00 + 链上 Split Gas；回笼现金 = 卖 YES/NO 所得 - 手续费
    capital_required = shares * 1.0 + gas_usd
    guaranteed_payout = yes_fill.total_notional_usd + no_fill.total_notional_usd - total_fee
    net_profit = guaranteed_payout - capital_required
    if net_profit < min_profit_usd:
        return None

    roi = net_profit / capital_required
    warnings = ["需先在 Polygon 链上调用 CTF Split 将 USDC 铸造为 YES+NO，注意链上确认延迟与盘口变动风险。"]

    legs = [
        TradeLeg(
            token_id=market.yes_token_id,
            side=Side.SELL,
            shares=shares,
            market_id=market.market_id,
            outcome_label="YES",
            top_price=yes_fill.top_price,
            vwap_price=yes_fill.vwap,
            fee_usd=yes_fill.fee_usd,
        ),
        TradeLeg(
            token_id=market.no_token_id,
            side=Side.SELL,
            shares=shares,
            market_id=market.market_id,
            outcome_label="NO",
            top_price=no_fill.top_price,
            vwap_price=no_fill.vwap,
            fee_usd=no_fill.fee_usd,
        ),
    ]

    return ArbOpportunity(
        strategy="binary_short_split",
        title=market.question,
        legs=legs,
        shares=shares,
        capital_required_usd=capital_required,
        guaranteed_payout_usd=guaranteed_payout,
        total_fee_usd=total_fee,
        gas_usd=gas_usd,
        net_profit_usd=net_profit,
        roi=roi,
        naive_top_profit_per_share=naive_edge,
        days_to_resolution=0.0,
        annualized_apy=None,
        can_instant_merge=True,
        warnings=warnings,
        timestamp=ts,
    )


# 批量扫描一批二元市场，返回所有双向套利机会（按净利润降序）
def scan_binary_markets(
    markets: list[BinaryMarket],
    books: dict[str, OrderBook],
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    now: datetime | None = None,
) -> list[ArbOpportunity]:
    found: list[ArbOpportunity] = []
    for mkt in markets:
        # dict.get 找不到键时返回 None，避免 books[...] 直接抛 KeyError
        yes_b = books.get(mkt.yes_token_id)
        no_b = books.get(mkt.no_token_id)
        if yes_b is None or no_b is None:
            continue
        long_opp = detect_binary_long_arb(
            mkt, yes_b, no_b, fee_model=fee_model, min_profit_usd=min_profit_usd, now=now
        )
        if long_opp is not None:
            found.append(long_opp)
        short_opp = detect_binary_short_split_arb(
            mkt, yes_b, no_b, fee_model=fee_model, min_profit_usd=min_profit_usd, now=now
        )
        if short_opp is not None:
            found.append(short_opp)
    return sorted(found, key=lambda o: o.net_profit_usd, reverse=True)
