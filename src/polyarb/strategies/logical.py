"""
声明式跨市场逻辑/组合套利（Combinatorial / Logical Arbitrage）。

用最基础的概率论不等式，跨越不同市场寻找“超级复制套利（Super-Replicating Arbitrage）”：

1. 逻辑蕴含（Implication: A => B）与阶梯单调性（Monotonic Ladder）：
   例：事件 A =“BTC 年底突破 $120k”，事件 B =“BTC 年底突破 $100k”。
   显然 A 发生则 B 必发生（A ⊆ B），因此数学上必然有 P(A) <= P(B)。
   如果市场定价违背了这一不等式，我们构造组合：【买 YES(B) + 买 NO(A)】：
   - 状态 (A=1, B=1)：YES(B) 赔 $1 + NO(A) 赔 $0 = $1
   - 状态 (A=0, B=1)：YES(B) 赔 $1 + NO(A) 赔 $1 = $2（白嫖的额外 Bonus！）
   - 状态 (A=0, B=0)：YES(B) 赔 $0 + NO(A) 赔 $1 = $1
   - 状态 (A=1, B=0)：逻辑上不可能发生！
   结论：只要 ask(YES_B) + ask(NO_A) < $1.00，无论世界怎么演变，保底拿回 $1.00（甚至可能拿 $2.00）！

2. 跨市场互斥（Mutual Exclusion: A ∩ B = ∅）：
   例：市场 A =“某队夺冠”，市场 B =“另一队夺冠”（分布在不同独立市场中）。
   显然 A 与 B 不可能同时发生，数学上必然有 P(A) + P(B) <= 1。
   构造组合：【买 NO(A) + 买 NO(B)】：
   - 状态 (1, 0) -> $1；状态 (0, 1) -> $1；状态 (0, 0) -> $2（Bonus！）；状态 (1, 1) 不可能！
   结论：只要 ask(NO_A) + ask(NO_B) < $1.00，保底拿回 $1.00！
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from polyarb.engine.fees import FeeModel, annualize_return
from polyarb.engine.matcher import max_profitable_shares_for_buy_bundle
from polyarb.models import ArbOpportunity, BinaryMarket, OrderBook, Side, TradeLeg


# 单条声明式逻辑约束规则（可在 YAML 中编写）
class LogicalRule(BaseModel):
    id: str
    # Literal[...] 限定 kind 字段只允许这三种字符串，写错时 Pydantic 会立即报错提醒
    kind: Literal["implies", "monotonic_ladder", "mutually_exclusive"]
    description: str = ""
    # implies 专用：strict_market_id => broad_market_id（例如 BTC>120k => BTC>100k）
    strict_market_id: str | None = None
    broad_market_id: str | None = None
    """
    monotonic_ladder 专用：按“条件从严到宽（事件概率由低到高）”排列的 market_id 列表。
    例如 [btc_gt_150k, btc_gt_120k, btc_gt_100k]，任意靠前的项都蕴含靠后的项。
    """
    ladder_market_ids: list[str] = Field(default_factory=list)
    # mutually_exclusive 专用：两两互斥的 market_id 列表
    exclusive_market_ids: list[str] = Field(default_factory=list)
    oracle_note: str = "请务必核对两个市场的结算规则、截止时间与数据源（UMA Oracle 风险）是否完全一致。"


# YAML 规则文件顶层结构
class LogicalRuleSet(BaseModel):
    rules: list[LogicalRule] = Field(default_factory=list)


# 从 YAML 文件加载声明式跨市场逻辑约束规则（空文件兜底为空字典再校验）
def load_logical_rules(yaml_path: str | Path) -> LogicalRuleSet:
    raw = yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8")) or {}
    return LogicalRuleSet.model_validate(raw)


# 检查单个蕴含对 strict_mkt (A) => broad_mkt (B)：买宽松条件的 YES(B) + 买严格条件的 NO(A)
def _check_implication_pair(
    rule_id: str,
    strict_mkt: BinaryMarket,
    broad_mkt: BinaryMarket,
    books: dict[str, OrderBook],
    fee_model: FeeModel,
    min_profit_usd: float,
    oracle_note: str,
    ts: datetime,
) -> ArbOpportunity | None:
    broad_yes_book = books.get(broad_mkt.yes_token_id)
    strict_no_book = books.get(strict_mkt.no_token_id)
    if broad_yes_book is None or strict_no_book is None:
        return None
    if broad_yes_book.best_ask is None or strict_no_book.best_ask is None:
        return None

    naive_edge = 1.0 - (broad_yes_book.best_ask + strict_no_book.best_ask)
    # 无论世界怎么演变，保底回款至少是 $1.00（落在中间状态时甚至能拿到 $2.00）
    shares, fills = max_profitable_shares_for_buy_bundle(
        books=[broad_yes_book, strict_no_book],
        target_payout_per_share=1.0,
        fee_model=fee_model,
    )
    if shares <= 0 or len(fills) != 2:
        return None

    broad_fill, strict_fill = fills
    total_fee = broad_fill.fee_usd + strict_fill.fee_usd
    gas_usd = fee_model.gas_usd_per_arb
    capital = broad_fill.total_notional_usd + strict_fill.total_notional_usd + total_fee + gas_usd
    guaranteed_payout = shares * 1.0
    net_profit = guaranteed_payout - capital
    if net_profit < min_profit_usd:
        return None

    roi = net_profit / capital
    # 跨市场组合无法提前 Merge，资金锁仓天数取决于两个市场中较晚结算的那一个（max(end_dates)）
    end_dates = [d for d in (strict_mkt.end_date, broad_mkt.end_date) if d is not None]
    days = max((max(end_dates) - ts).total_seconds() / 86400.0, 0.0) if end_dates else None
    apy = annualize_return(roi, days) if (days is not None and days > 0) else None

    legs = [
        TradeLeg(
            token_id=broad_mkt.yes_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=broad_mkt.market_id,
            outcome_label=f"YES({broad_mkt.outcome_name or broad_mkt.market_id})",
            top_price=broad_fill.top_price,
            vwap_price=broad_fill.vwap,
            fee_usd=broad_fill.fee_usd,
        ),
        TradeLeg(
            token_id=strict_mkt.no_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=strict_mkt.market_id,
            outcome_label=f"NO({strict_mkt.outcome_name or strict_mkt.market_id})",
            top_price=strict_fill.top_price,
            vwap_price=strict_fill.vwap,
            fee_usd=strict_fill.fee_usd,
        ),
    ]

    return ArbOpportunity(
        strategy="logical_implication",
        title=f"[逻辑蕴含 {rule_id}] {strict_mkt.market_id} => {broad_mkt.market_id}",
        legs=legs,
        shares=shares,
        capital_required_usd=capital,
        guaranteed_payout_usd=guaranteed_payout,
        total_fee_usd=total_fee,
        gas_usd=gas_usd,
        net_profit_usd=net_profit,
        roi=roi,
        naive_top_profit_per_share=naive_edge,
        days_to_resolution=days,
        annualized_apy=apy,
        can_instant_merge=False,  # 跨市场持仓无法在链上 Merge，必须锁仓至结算（或逢高平仓）
        warnings=[
            oracle_note,
            "跨市场逻辑组合无法链上 Merge，资金将锁仓至结算；若落在中间区间（B发生但A未发生）可额外拿到 $2/份 Bonus！",
        ],
        timestamp=ts,
    )


# 检查互斥对 (A ∩ B = ∅)：买 NO(A) + 买 NO(B)，保底拿回 $1.00
def _check_mutual_exclusion_pair(
    rule_id: str,
    mkt_a: BinaryMarket,
    mkt_b: BinaryMarket,
    books: dict[str, OrderBook],
    fee_model: FeeModel,
    min_profit_usd: float,
    oracle_note: str,
    ts: datetime,
) -> ArbOpportunity | None:
    no_a_book = books.get(mkt_a.no_token_id)
    no_b_book = books.get(mkt_b.no_token_id)
    if no_a_book is None or no_b_book is None:
        return None
    if no_a_book.best_ask is None or no_b_book.best_ask is None:
        return None

    naive_edge = 1.0 - (no_a_book.best_ask + no_b_book.best_ask)
    shares, fills = max_profitable_shares_for_buy_bundle(
        books=[no_a_book, no_b_book],
        target_payout_per_share=1.0,
        fee_model=fee_model,
    )
    if shares <= 0 or len(fills) != 2:
        return None

    fill_a, fill_b = fills
    total_fee = fill_a.fee_usd + fill_b.fee_usd
    gas_usd = fee_model.gas_usd_per_arb
    capital = fill_a.total_notional_usd + fill_b.total_notional_usd + total_fee + gas_usd
    guaranteed_payout = shares * 1.0
    net_profit = guaranteed_payout - capital
    if net_profit < min_profit_usd:
        return None

    roi = net_profit / capital
    end_dates = [d for d in (mkt_a.end_date, mkt_b.end_date) if d is not None]
    days = max((max(end_dates) - ts).total_seconds() / 86400.0, 0.0) if end_dates else None
    apy = annualize_return(roi, days) if (days is not None and days > 0) else None

    legs = [
        TradeLeg(
            token_id=mkt_a.no_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=mkt_a.market_id,
            outcome_label=f"NO({mkt_a.outcome_name or mkt_a.market_id})",
            top_price=fill_a.top_price,
            vwap_price=fill_a.vwap,
            fee_usd=fill_a.fee_usd,
        ),
        TradeLeg(
            token_id=mkt_b.no_token_id,
            side=Side.BUY,
            shares=shares,
            market_id=mkt_b.market_id,
            outcome_label=f"NO({mkt_b.outcome_name or mkt_b.market_id})",
            top_price=fill_b.top_price,
            vwap_price=fill_b.vwap,
            fee_usd=fill_b.fee_usd,
        ),
    ]

    return ArbOpportunity(
        strategy="logical_mutual_exclusion",
        title=f"[逻辑互斥 {rule_id}] {mkt_a.market_id} ⊥ {mkt_b.market_id}",
        legs=legs,
        shares=shares,
        capital_required_usd=capital,
        guaranteed_payout_usd=guaranteed_payout,
        total_fee_usd=total_fee,
        gas_usd=gas_usd,
        net_profit_usd=net_profit,
        roi=roi,
        naive_top_profit_per_share=naive_edge,
        days_to_resolution=days,
        annualized_apy=apy,
        can_instant_merge=False,
        warnings=[
            oracle_note,
            "若 A 和 B 均未发生，组合将赔付 $2/份（额外 Bonus）；但请确认两者确实无法同时结算为 YES。",
        ],
        timestamp=ts,
    )


# 按声明式规则集检测全部跨市场逻辑套利机会
def detect_logical_arbs(
    rule_set: LogicalRuleSet,
    markets_by_id: dict[str, BinaryMarket],
    books: dict[str, OrderBook],
    fee_model: FeeModel | None = None,
    min_profit_usd: float = 0.01,
    now: datetime | None = None,
) -> list[ArbOpportunity]:
    fees = fee_model or FeeModel()
    ts = now or datetime.now(timezone.utc)
    found: list[ArbOpportunity] = []

    for rule in rule_set.rules:
        if rule.kind == "implies":
            if not rule.strict_market_id or not rule.broad_market_id:
                continue
            m_strict = markets_by_id.get(rule.strict_market_id)
            m_broad = markets_by_id.get(rule.broad_market_id)
            if m_strict and m_broad:
                opp = _check_implication_pair(
                    rule.id, m_strict, m_broad, books, fees, min_profit_usd, rule.oracle_note, ts
                )
                if opp is not None:
                    found.append(opp)

        elif rule.kind == "monotonic_ladder":
            # 阶梯单调性自动展开：对于 [最严, 较严, 较宽, 最宽]，任意 i < j 都满足 ladder[i] => ladder[j]
            ids = rule.ladder_market_ids
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    m_strict = markets_by_id.get(ids[i])
                    m_broad = markets_by_id.get(ids[j])
                    if m_strict and m_broad:
                        opp = _check_implication_pair(
                            rule.id, m_strict, m_broad, books, fees, min_profit_usd, rule.oracle_note, ts
                        )
                        if opp is not None:
                            found.append(opp)

        elif rule.kind == "mutually_exclusive":
            # 两两互斥展开：列表中任意两个市场 (i < j) 都不能同时为 YES
            ids = rule.exclusive_market_ids
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    m_a = markets_by_id.get(ids[i])
                    m_b = markets_by_id.get(ids[j])
                    if m_a and m_b:
                        opp = _check_mutual_exclusion_pair(
                            rule.id, m_a, m_b, books, fees, min_profit_usd, rule.oracle_note, ts
                        )
                        if opp is not None:
                            found.append(opp)

    return sorted(found, key=lambda o: o.net_profit_usd, reverse=True)
