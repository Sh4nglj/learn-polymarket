"""多选一互斥市场套利（NegRisk Multi-Outcome Arbitrage）。

核心公式（概率论的“互斥且穷尽事件”概率之和等于 1）：
    假设一个大事件有 N 个互斥且穷尽的子结果（例如候选人 A、B、C、Other），
    到期时【恰好有 1 个】子结果的 YES 赔付 $1.00，其余 N-1 个归零。
    因此：sum(P(YES_i)) = 1.00。

两种套利方向：
1. 全买 YES（Long All-YES）：
   当 sum(ask(YES_i)) < $1.00 时，买入等份的全部 N 个 YES_i，到期必中 1 个拿回 $1.00。
2. 全卖 YES / 等价全买 NO（Short All-YES / NegRisk Conversion）：
   当 sum(bid(YES_i)) > $1.00 时：
   - 视角 A：买入全部 N 个 NO_i，因为必有 N-1 个结果不发生，保底拿回 $(N-1)；
     在互补盘口下 ask(NO_i) = 1 - bid(YES_i)，总花费 = N - sum(bid(YES_i)) < N - 1，稳赚 sum(bid(YES_i)) - 1！
   - 视角 B：在 Polymarket NegRisk Adapter 中可直接把 NO 转换为其他所有选项的 YES + USDC 释放资金。

新手必避的大坑：
- 非穷尽陷阱（Non-Exhaustive Trap）：如果事件没有 “Other” 兜底项或允许官方中途新增候选人，
  买齐现有 N 个 YES 并不保证必中 1 个！
- 木桶效应 + 单腿风险（Leg Risk）：N 条腿里只要最冷门的那 1 条腿深度只有 3 份，或者下单时 1 条腿没成交，
  整个套利就会卡壳甚至裸奔！
"""

from __future__ import annotations

from datetime import datetime, timezone

from polyarb.engine.fees import FeeModel, annualize_return
from polyarb.engine.matcher import (
    max_profitable_shares_for_buy_bundle,
    max_profitable_shares_for_sell_bundle,
)
from polyarb.models import ArbOpportunity, NegRiskEvent, OrderBook, Side, TradeLeg


def _days_until(end_date: datetime | None, now: datetime) -> float | None:
    if end_date is None:
        return None
    delta = (end_date - now).total_seconds() / 86400.0
    return max(delta, 0.0) if delta > 0 else None


def detect_negrisk_long_all_yes(
    event: NegRiskEvent,
    books: dict[str, OrderBook],
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    min_edge_per_share: float = 0.0,
    now: datetime | None = None,
) -> ArbOpportunity | None:
    """检测 NegRisk 多选一事件的【全买 YES 套利（sum(ask(YES_i)) < $1）】。"""
    if len(event.markets) < 2:
        return None

    yes_books: list[OrderBook] = []
    for mkt in event.markets:
        b = books.get(mkt.yes_token_id)
        if b is None or b.best_ask is None:
            return None
        yes_books.append(b)

    fees = fee_model or FeeModel()
    ts = now or datetime.now(timezone.utc)
    naive_edge = 1.0 - sum(b.best_ask for b in yes_books if b.best_ask is not None)

    shares, fills = max_profitable_shares_for_buy_bundle(
        books=yes_books,
        target_payout_per_share=1.0,
        fee_model=fees,
        min_edge_per_share=min_edge_per_share,
    )
    if shares <= 0 or len(fills) != len(event.markets):
        return None

    total_notional = sum(f.total_notional_usd for f in fills)
    total_fee = sum(f.fee_usd for f in fills)
    gas_usd = fees.gas_usd_per_arb
    capital_required = total_notional + total_fee + gas_usd
    guaranteed_payout = shares * 1.0
    net_profit = guaranteed_payout - capital_required
    if net_profit < min_profit_usd:
        return None

    roi = net_profit / capital_required
    days = _days_until(event.end_date, ts)
    apy = annualize_return(roi, days) if days is not None else None

    warnings: list[str] = []
    if not event.is_exhaustive:
        warnings.append(
            "【高危】该事件可能非穷尽（允许新增选项或缺少 Other 兜底），买齐当前 YES 并非严格无风险！"
        )
    if len(event.markets) >= 4:
        warnings.append(f"组合包含 {len(event.markets)} 条腿，实盘并发下单的单腿失手风险（Leg Risk）显著上升。")

    legs = [
        TradeLeg(
            token_id=mkt.yes_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=mkt.market_id,
            outcome_label=f"YES({mkt.outcome_name or mkt.question[:20]})",
            top_price=fill.top_price,
            vwap_price=fill.vwap,
            fee_usd=fill.fee_usd,
        )
        for mkt, fill in zip(event.markets, fills)
    ]

    return ArbOpportunity(
        strategy="negrisk_long_all_yes",
        title=f"[NegRisk全买YES] {event.title}",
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
        can_instant_merge=False,  # 通常需持仓至结算，或通过 NegRisk 合约进一步转换
        warnings=warnings,
        timestamp=ts,
    )


def detect_negrisk_short_all_yes(
    event: NegRiskEvent,
    books: dict[str, OrderBook],
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    min_edge_per_share: float = 0.0,
    now: datetime | None = None,
) -> ArbOpportunity | None:
    """检测 NegRisk 多选一事件的【溢价全卖 YES / 等价全买 NO 套利（sum(bid(YES_i)) > $1）】。

    这里演示更直接的买齐全部 N 个 NO_i 方式（不需要提前持有 YES，只要准备 $(N - sum(bid)) 本金，
    若盘口提供 NO 卖盘则直接沿 NO 的 asks 逐档撮合；若仅有 YES 盘口则利用 bid(YES) 对偶计算）。
    """
    if len(event.markets) < 2:
        return None

    fees = fee_model or FeeModel()
    ts = now or datetime.now(timezone.utc)
    n = len(event.markets)

    # 优先使用真实的 NO 订单簿卖盘（买齐 N 个 NO，保底拿回 N-1 美元）
    no_books = [books.get(mkt.no_token_id) for mkt in event.markets]
    if all(b is not None and b.best_ask is not None for b in no_books):
        valid_no_books = [b for b in no_books if b is not None]
        naive_edge = (n - 1.0) - sum(b.best_ask for b in valid_no_books if b.best_ask is not None)
        shares, fills = max_profitable_shares_for_buy_bundle(
            books=valid_no_books,
            target_payout_per_share=float(n - 1),
            fee_model=fees,
            min_edge_per_share=min_edge_per_share,
        )
        if shares <= 0 or len(fills) != n:
            return None

        total_notional = sum(f.total_notional_usd for f in fills)
        total_fee = sum(f.fee_usd for f in fills)
        gas_usd = fees.gas_usd_per_arb
        capital_required = total_notional + total_fee + gas_usd
        guaranteed_payout = shares * float(n - 1)
        net_profit = guaranteed_payout - capital_required
        if net_profit < min_profit_usd:
            return None

        roi = net_profit / capital_required
        days = _days_until(event.end_date, ts)
        apy = annualize_return(roi, days) if days is not None else None
        warnings = [
            f"直接全买 {n} 个 NO 占用本金约为 {n-1} 倍（${capital_required:.2f}），实盘常借助 NegRisk Adapter Convert 提前释放保证金。"
        ]
        legs = [
            TradeLeg(
                token_id=mkt.no_token_id,
                side=Side.BUY,
                shares=shares,
                market_id=mkt.market_id,
                outcome_label=f"NO({mkt.outcome_name or mkt.question[:20]})",
                top_price=fill.top_price,
                vwap_price=fill.vwap,
                fee_usd=fill.fee_usd,
            )
            for mkt, fill in zip(event.markets, fills)
        ]
        return ArbOpportunity(
            strategy="negrisk_short_all_yes",
            title=f"[NegRisk全买NO/溢价] {event.title}",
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
            can_instant_merge=True,  # NegRisk Convert 可释放大部分本金
            warnings=warnings,
            timestamp=ts,
        )

    # 备选：如果样本里只有 YES 买盘，则按 Split 铸造全套后全卖 YES 模拟
    yes_books = [books.get(mkt.yes_token_id) for mkt in event.markets]
    if not all(b is not None and b.best_bid is not None for b in yes_books):
        return None
    valid_yes_books = [b for b in yes_books if b is not None]
    naive_edge = sum(b.best_bid for b in valid_yes_books if b.best_bid is not None) - 1.0
    shares, fills = max_profitable_shares_for_sell_bundle(
        books=valid_yes_books,
        mint_cost_per_share=1.0,
        fee_model=fees,
        min_edge_per_share=min_edge_per_share,
    )
    if shares <= 0 or len(fills) != n:
        return None

    total_fee = sum(f.fee_usd for f in fills)
    gas_usd = fees.gas_usd_per_arb
    capital_required = shares * 1.0 + gas_usd
    guaranteed_payout = sum(f.total_notional_usd for f in fills) - total_fee
    net_profit = guaranteed_payout - capital_required
    if net_profit < min_profit_usd:
        return None

    legs = [
        TradeLeg(
            token_id=mkt.yes_token_id,
            side=Side.SELL,
            shares=shares,
            market_id=mkt.market_id,
            outcome_label=f"SELL YES({mkt.outcome_name or mkt.question[:20]})",
            top_price=fill.top_price,
            vwap_price=fill.vwap,
            fee_usd=fill.fee_usd,
        )
        for mkt, fill in zip(event.markets, fills)
    ]
    return ArbOpportunity(
        strategy="negrisk_short_all_yes",
        title=f"[NegRisk拆卖YES] {event.title}",
        legs=legs,
        shares=shares,
        capital_required_usd=capital_required,
        guaranteed_payout_usd=guaranteed_payout,
        total_fee_usd=total_fee,
        gas_usd=gas_usd,
        net_profit_usd=net_profit,
        roi=net_profit / capital_required,
        naive_top_profit_per_share=naive_edge,
        days_to_resolution=0.0,
        annualized_apy=None,
        can_instant_merge=True,
        warnings=["基于 YES 买盘铸造拆卖模型估算，实盘需核对 NegRisk 转换合约 Gas 与流动性。"],
        timestamp=ts,
    )


def scan_negrisk_events(
    events: list[NegRiskEvent],
    books: dict[str, OrderBook],
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    now: datetime | None = None,
) -> list[ArbOpportunity]:
    """批量扫描所有 NegRisk 多选一事件。"""
    found: list[ArbOpportunity] = []
    for ev in events:
        long_opp = detect_negrisk_long_all_yes(
            ev, books, fee_model=fee_model, min_profit_usd=min_profit_usd, now=now
        )
        if long_opp is not None:
            found.append(long_opp)
        short_opp = detect_negrisk_short_all_yes(
            ev, books, fee_model=fee_model, min_profit_usd=min_profit_usd, now=now
        )
        if short_opp is not None:
            found.append(short_opp)
    return sorted(found, key=lambda o: o.net_profit_usd, reverse=True)
