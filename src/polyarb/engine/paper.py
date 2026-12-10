"""
纸面模拟盘（Paper Trading Account）与 JSONL 行情回放引擎（Replay Engine）。

核心概念（量化回测基础）：
- 现金（Cash） vs 锁定资金（Locked Capital）：
  套利买入 YES+NO 后，如果不做链上 Merge，本金会一直锁到事件结算那天才能回来！
  模拟盘明确区分“可用现金”与“锁仓本金”，帮助你体会资金利用率（Capital Efficiency）。
- 冷却时间（Cooldown）：
  同一套利盘口在连续几秒内可能被反复扫描到；真实市场里你吃完一次盘口就没了，
  因此回放引擎对同一事件/策略加入冷却或盘口去重，防止回测虚增收益（新手常见回测 Bug！）。
- 最大回撤（Max Drawdown）：
  账户权益从历史最高点跌到最低谷的最大幅度，用来衡量策略的“心脏承受能力”。
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel

from polyarb.engine.fees import annualize_return
from polyarb.engine.leg_risk import LegRiskConfig, simulate_leg_risk_execution
from polyarb.models import ArbOpportunity, OrderBook, Side


# 单笔纸面模拟成交记录
class PaperTradeRecord(BaseModel):
    timestamp: datetime
    strategy: str
    title: str
    shares: float
    capital_used_usd: float
    ideal_profit_usd: float
    realized_pnl_usd: float
    fee_and_gas_usd: float
    all_legs_filled: bool
    recovery_action: str
    settled_immediately: bool
    note: str = ""


# 纸面模拟盘 / 回放汇总战报
class PaperReport(BaseModel):
    initial_cash_usd: float
    ending_cash_usd: float
    locked_capital_usd: float
    ending_equity_usd: float
    total_realized_pnl_usd: float
    total_return_pct: float
    max_drawdown_pct: float
    trades_executed: int
    trades_skipped_insufficient_cash: int
    trades_full_fill: int
    trades_leg_failed: int
    total_fees_and_gas_usd: float
    avg_roi_per_trade_pct: float
    estimated_apy_pct: float | None = None
    trades: list[PaperTradeRecord] = []


# 纸面模拟盘账户：零资金风险体验完整资金管理、锁仓与单腿风险
class PaperAccount:
    def __init__(
        self,
        initial_cash_usd: float = 1000.0,
        max_allocation_per_trade_pct: float = 0.25,
        instant_merge: bool = True,
        leg_risk: LegRiskConfig | None = None,
    ) -> None:
        self.initial_cash_usd = initial_cash_usd
        self.cash_usd = initial_cash_usd
        self.locked_capital_usd = 0.0
        self.pending_guaranteed_profit_usd = 0.0
        self.max_allocation_per_trade_pct = max_allocation_per_trade_pct
        self.instant_merge = instant_merge
        self.leg_risk = leg_risk or LegRiskConfig(enabled=False)
        self._rng = random.Random(self.leg_risk.seed)

        self.trades: list[PaperTradeRecord] = []
        self.skipped_insufficient_cash = 0
        self._peak_equity = initial_cash_usd
        self._max_drawdown = 0.0

    # 当前账户总权益 = 可用现金 + 锁仓本金 + 已锁定待结算保底利润
    @property
    def equity_usd(self) -> float:
        return self.cash_usd + self.locked_capital_usd + self.pending_guaranteed_profit_usd

    # 每次资金变动后更新历史最高权益与最大回撤（Max Drawdown）
    def _update_drawdown(self) -> None:
        eq = self.equity_usd
        if eq > self._peak_equity:
            self._peak_equity = eq
        if self._peak_equity > 0:
            dd = (self._peak_equity - eq) / self._peak_equity
            if dd > self._max_drawdown:
                self._max_drawdown = dd

    # 按仓位上限和可用现金执行一笔模拟套利交易
    def execute(
        self,
        opportunity: ArbOpportunity,
        books: dict[str, OrderBook] | None = None,
    ) -> PaperTradeRecord | None:
        # 单笔最多动用总权益的 max_allocation_per_trade_pct（默认 25%）；可用现金不足 $1 时跳过
        max_capital = self.equity_usd * self.max_allocation_per_trade_pct
        usable_capital = min(self.cash_usd, max_capital)
        if usable_capital < 1.0:
            self.skipped_insufficient_cash += 1
            return None

        # 如果机会所需本金超过单笔上限，则按比例缩小份数（保守假设滑点不更差）
        scale = 1.0
        if opportunity.capital_required_usd > usable_capital:
            scale = usable_capital / opportunity.capital_required_usd

        # model_copy(update=...) 复制并局部修改 Pydantic 模型，避免污染原对象
        scaled_opp = opportunity.model_copy(
            update={
                "shares": opportunity.shares * scale,
                "capital_required_usd": opportunity.capital_required_usd * scale,
                "guaranteed_payout_usd": opportunity.guaranteed_payout_usd * scale,
                "total_fee_usd": opportunity.total_fee_usd * scale,
                # Gas 是固定成本，不随份数缩小
                "net_profit_usd": (opportunity.net_profit_usd + opportunity.gas_usd) * scale - opportunity.gas_usd,
                "legs": [
                    leg.model_copy(update={"shares": leg.shares * scale, "fee_usd": leg.fee_usd * scale})
                    for leg in opportunity.legs
                ],
            }
        )
        # 缩小后连 Gas 都赚不回来就不做
        if scaled_opp.net_profit_usd <= 0:
            return None

        outcome = simulate_leg_risk_execution(
            scaled_opp,
            books=books,
            config=self.leg_risk,
            rng=self._rng,
        )

        """
        判断是否能立即回笼本金：
        1. 单腿平仓止损（unwind）：立刻结算盈亏，本金即时退回现金；
        2. 开启 instant_merge 且该策略支持 CTF Split/Merge：即时回笼本金+利润；
        3. 否则进入资金锁仓，待到期调用 settle_all_locked 时再连本带利释放。
        """
        settled_now = (
            (not outcome.all_legs_filled and outcome.recovery_action == "unwind")
            or (self.instant_merge and scaled_opp.can_instant_merge)
        )

        if settled_now:
            self.cash_usd += outcome.realized_pnl_usd
        else:
            self.cash_usd -= scaled_opp.capital_required_usd
            self.locked_capital_usd += scaled_opp.capital_required_usd
            self.pending_guaranteed_profit_usd += outcome.realized_pnl_usd

        self._update_drawdown()

        record = PaperTradeRecord(
            timestamp=scaled_opp.timestamp,
            strategy=scaled_opp.strategy,
            title=scaled_opp.title,
            shares=scaled_opp.shares,
            capital_used_usd=scaled_opp.capital_required_usd,
            ideal_profit_usd=scaled_opp.net_profit_usd,
            realized_pnl_usd=outcome.realized_pnl_usd,
            fee_and_gas_usd=scaled_opp.total_fee_usd + scaled_opp.gas_usd,
            all_legs_filled=outcome.all_legs_filled,
            recovery_action=outcome.recovery_action,
            settled_immediately=settled_now,
            note=outcome.note,
        )
        self.trades.append(record)
        return record

    # 模拟所有锁仓事件到期结算，释放锁仓本金与已锁定利润回现金
    def settle_all_locked(self) -> None:
        self.cash_usd += self.locked_capital_usd + self.pending_guaranteed_profit_usd
        self.locked_capital_usd = 0.0
        self.pending_guaranteed_profit_usd = 0.0
        self._update_drawdown()

    # 生成结构化战报
    def report(self, horizon_days: float | None = None) -> PaperReport:
        total_pnl = self.equity_usd - self.initial_cash_usd
        total_ret = total_pnl / self.initial_cash_usd if self.initial_cash_usd > 0 else 0.0
        full_fills = sum(1 for t in self.trades if t.all_legs_filled)
        leg_fails = len(self.trades) - full_fills
        total_fees = sum(t.fee_and_gas_usd for t in self.trades)
        rois = [t.realized_pnl_usd / t.capital_used_usd for t in self.trades if t.capital_used_usd > 0]
        avg_roi = (sum(rois) / len(rois)) if rois else 0.0

        est_apy = None
        if horizon_days is not None and horizon_days > 0:
            apy = annualize_return(total_ret, horizon_days, compound=False)
            est_apy = apy * 100.0 if apy is not None else None

        return PaperReport(
            initial_cash_usd=self.initial_cash_usd,
            ending_cash_usd=self.cash_usd,
            locked_capital_usd=self.locked_capital_usd,
            ending_equity_usd=self.equity_usd,
            total_realized_pnl_usd=total_pnl,
            total_return_pct=total_ret * 100.0,
            max_drawdown_pct=self._max_drawdown * 100.0,
            trades_executed=len(self.trades),
            trades_skipped_insufficient_cash=self.skipped_insufficient_cash,
            trades_full_fill=full_fills,
            trades_leg_failed=leg_fails,
            total_fees_and_gas_usd=total_fees,
            avg_roi_per_trade_pct=avg_roi * 100.0,
            estimated_apy_pct=est_apy,
            trades=list(self.trades),
        )


"""
JSONL 行情录制流回放引擎。

每行 JSON 支持两种帧格式：
1. `{"type": "book_snapshot", "timestamp": "...", "token_id": "...", "bids": [...], "asks": [...]}`
2. `{"type": "price_change", "timestamp": "...", "token_id": "...", "side": "BUY"|"SELL", "price": 0.5, "size": 100}`
"""
@dataclass
class ReplayEngine:
    account: PaperAccount
    scanner: Callable[[dict[str, OrderBook], datetime], list[ArbOpportunity]]
    cooldown_seconds: float = 5.0
    _last_executed_at: dict[str, datetime] = field(default_factory=dict)

    # 读取 JSONL 文件，按时间顺序重建盘口并驱动策略与模拟盘回放
    def replay_file(self, jsonl_path: str | Path, settle_at_end: bool = True) -> PaperReport:
        books: dict[str, OrderBook] = {}
        first_ts: datetime | None = None
        last_ts: datetime | None = None

        path = Path(jsonl_path)
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                event = json.loads(line)
                ts_raw = event.get("timestamp")
                ts = (
                    datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                    if isinstance(ts_raw, str)
                    else datetime.now(timezone.utc)
                )
                first_ts = first_ts or ts
                last_ts = ts

                ev_type = event.get("type")
                token_id = str(event["token_id"])

                # 逐帧重建盘口：收到 snapshot 全量替换，收到 price_change 局部增量修改
                if ev_type == "book_snapshot":
                    books[token_id] = OrderBook.from_raw_levels(
                        token_id=token_id,
                        raw_bids=event.get("bids", []),
                        raw_asks=event.get("asks", []),
                        timestamp=ts,
                    )
                elif ev_type == "price_change":
                    if token_id not in books:
                        books[token_id] = OrderBook(token_id=token_id, timestamp=ts)
                    side = Side(str(event["side"]).upper())
                    books[token_id].apply_delta(
                        side=side,
                        price=float(event["price"]),
                        size=float(event["size"]),
                        timestamp=ts,
                    )
                else:
                    continue

                # 每次盘口更新后触发扫描，并用 cooldown_seconds 防止同一条机会在连续多帧里被重复“刷单”
                opportunities = self.scanner(books, ts)
                for opp in opportunities:
                    key = f"{opp.strategy}:{opp.title}"
                    prev = self._last_executed_at.get(key)
                    if prev is not None and (ts - prev).total_seconds() < self.cooldown_seconds:
                        continue
                    rec = self.account.execute(opp, books=books)
                    if rec is not None:
                        self._last_executed_at[key] = ts

        # 回放结束后，可选择将所有尚未到期的锁仓头寸模拟结算，算出最终账户权益
        if settle_at_end:
            self.account.settle_all_locked()

        horizon_days = None
        if first_ts and last_ts and last_ts > first_ts:
            horizon_days = max((last_ts - first_ts).total_seconds() / 86400.0, 1.0 / 24.0)
        return self.account.report(horizon_days=horizon_days)
