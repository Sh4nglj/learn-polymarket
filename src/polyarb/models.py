"""
核心领域模型（Domain Models）。

用最直观的数据结构表达 Polymarket 预测市场中的核心对象：
- PriceLevel / OrderBook：订单簿与挂单档位（L2 Depth）
- BinaryMarket / NegRiskEvent：二元市场与多选一互斥事件
- TradeLeg / ArbOpportunity：套利机会及其各条交易腿（Legs）
- MarketSnapshot：用于录制与离线回放的盘口快照
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


# 买卖方向（Order Side）
class Side(str, Enum):
    BUY = "BUY"    # 买入（主动吃单时消耗卖盘 Asks）
    SELL = "SELL"  # 卖出（主动吃单时消耗买盘 Bids）


"""
订单簿中的单个价格档位（Price Level）。

在 Polymarket 中，价格范围为 [0, 1]（单位：USDC），
可以直觉地理解为市场给出的“隐含概率（Implied Probability）”。
例如 price=0.62, size=150 表示：有人愿意以 $0.62/份 买卖 150 份合约。
"""
class PriceLevel(BaseModel):
    # Field(..., ge=0.0, le=1.0) 是 Pydantic 的字段校验规则：强制要求价格在 [0, 1] 之间，份数 > 0
    price: float = Field(..., ge=0.0, le=1.0, description="单份价格（USDC，范围 0~1）")
    size: float = Field(..., gt=0.0, description="该价位可成交份数（Shares）")

    # 该档位的名义资金额（美元）= 价格 × 份数；@property 让调用方直接用 .notional_usd 读取
    @property
    def notional_usd(self) -> float:
        return self.price * self.size


"""
单个结果代币（Token）的二级订单簿（L2 Order Book）。

关键规则（新手必记）：
- bids（买盘）：想买的人出的价，必须按价格【从高到低】排序，bids[0] 是买一价（Best Bid）。
- asks（卖盘）：想卖的人要的价，必须按价格【从低到高】排序，asks[0] 是卖一价（Best Ask）。
Polymarket 官方 API 返回的档位并不总是按最优价排在最前，因此这里在构造时统一强制排序。
"""
class OrderBook(BaseModel):
    token_id: str
    # default_factory=list 让每个实例各自创建新列表；lambda 在新建对象时才取当前 UTC 时间
    bids: list[PriceLevel] = Field(default_factory=list)
    asks: list[PriceLevel] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # 买盘按价格从高到低排：@field_validator 会在创建 OrderBook 时自动触发，出价最高的排在 bids[0]
    @field_validator("bids")
    @classmethod
    def _sort_bids_desc(cls, levels: list[PriceLevel]) -> list[PriceLevel]:
        return sorted(levels, key=lambda lv: lv.price, reverse=True)

    # 卖盘按价格从低到高排：要价最低的排在 asks[0]
    @field_validator("asks")
    @classmethod
    def _sort_asks_asc(cls, levels: list[PriceLevel]) -> list[PriceLevel]:
        return sorted(levels, key=lambda lv: lv.price)

    """
    从 Polymarket CLOB API 原始 JSON 构造已排序的 OrderBook。
    过滤掉份数 <= 0 或价格不在 [0, 1] 的脏数据后，调用 cls(...) 自动触发上面的排序校验器。
    """
    @classmethod
    def from_raw_levels(
        cls,
        token_id: str,
        raw_bids: list[dict[str, Any]],
        raw_asks: list[dict[str, Any]],
        timestamp: datetime | None = None,
    ) -> OrderBook:
        bids = [
            PriceLevel(price=float(item["price"]), size=float(item["size"]))
            for item in raw_bids
            if float(item.get("size", 0)) > 0 and 0.0 <= float(item.get("price", -1)) <= 1.0
        ]
        asks = [
            PriceLevel(price=float(item["price"]), size=float(item["size"]))
            for item in raw_asks
            if float(item.get("size", 0)) > 0 and 0.0 <= float(item.get("price", -1)) <= 1.0
        ]
        return cls(
            token_id=token_id,
            bids=bids,
            asks=asks,
            timestamp=timestamp or datetime.now(timezone.utc),
        )

    # 买一价（Best Bid）：当前市场上最高的收购报价；买盘为空时返回 None
    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    # 卖一价（Best Ask）：当前市场上最低的出售报价；卖盘为空时返回 None
    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    # 中间价（Mid Price）= (买一价 + 卖一价) / 2
    @property
    def mid_price(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2.0

    # 买卖价差（Bid-Ask Spread）= 卖一价 - 买一价；价差越小，流动性通常越好
    @property
    def spread(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    # 买盘累计挂单总份数
    @property
    def total_bid_size(self) -> float:
        return sum(lv.size for lv in self.bids)

    # 卖盘累计挂单总份数
    @property
    def total_ask_size(self) -> float:
        return sum(lv.size for lv in self.asks)

    """
    应用一条 WebSocket 增量更新（Incremental Update）。

    规则：
    - size <= 0：表示该价位的挂单全部被吃光或撤单，仅删除旧档位。
    - size > 0：更新或插入该价位的最新挂单量，并手动重新保持有序（直接赋值不会触发构造校验器）。
    """
    def apply_delta(self, side: Side, price: float, size: float, timestamp: datetime | None = None) -> None:
        levels = self.bids if side == Side.BUY else self.asks
        # 用极小误差 (1e-9) 比较浮点数价格，避免二进制浮点精度偏差导致匹配不到原档位
        remaining = [lv for lv in levels if abs(lv.price - price) > 1e-9]
        if size > 0 and 0.0 <= price <= 1.0:
            remaining.append(PriceLevel(price=price, size=size))

        if side == Side.BUY:
            self.bids = sorted(remaining, key=lambda lv: lv.price, reverse=True)
        else:
            self.asks = sorted(remaining, key=lambda lv: lv.price)

        if timestamp is not None:
            self.timestamp = timestamp


"""
Polymarket 上的单个二元预测市场（Binary Market）。

每个二元市场只有两个互补结果：YES 与 NO。
到期结算时，发生的结果赔付 $1.00 USDC，未发生的结果归零（$0.00）。
"""
class BinaryMarket(BaseModel):
    market_id: str
    question: str
    yes_token_id: str
    no_token_id: str
    slug: str = ""
    end_date: datetime | None = None
    neg_risk: bool = False
    active: bool = True
    event_id: str | None = None
    event_title: str | None = None
    outcome_name: str | None = None  # 在 NegRisk 多选一事件中代表该子选项名称（如 "Candidate A"）


"""
多选一互斥事件（NegRisk Multi-Outcome Event）。

例如“谁会赢得 2028 年大选？”包含 N 个候选人的子市场。
理论上互斥且穷尽时，最终恰好有 1 个子市场结算为 YES（$1），其余 N-1 个结算为 $0。

重要风控字段：is_exhaustive（是否穷尽所有可能结果）。
若市场允许后续新增候选人或缺少“Other/其他”兜底项，则买齐当前所有 YES 并不是真正无风险的！
"""
class NegRiskEvent(BaseModel):
    event_id: str
    title: str
    slug: str = ""
    markets: list[BinaryMarket] = Field(default_factory=list)
    is_exhaustive: bool = True
    end_date: datetime | None = None


"""
套利组合中的单条交易腿（Leg）。

套利往往需要同时执行 2 条甚至 N 条腿（例如同时买 YES 和买 NO）。
"""
class TradeLeg(BaseModel):
    token_id: str
    side: Side
    shares: float = Field(..., gt=0.0)
    market_id: str = ""
    outcome_label: str = ""
    top_price: float = Field(..., ge=0.0, le=1.0, description="下单时的盘口最优价（卖一或买一）")
    vwap_price: float = Field(..., ge=0.0, le=1.0, description="按 L2 深度逐档吃单后的成交均价（VWAP）")
    fee_usd: float = Field(default=0.0, ge=0.0, description="该腿预计交易手续费（USDC）")

    # 该腿不含手续费的成交名义金额
    @property
    def notional_usd(self) -> float:
        return self.shares * self.vwap_price

    """
    单份滑点（Slippage）：实际成交均价相比最优价变差了多少。
    买入时均价越高越吃亏（vwap > top），卖出时均价越低越吃亏（vwap < top）；用 max(0.0, ...) 防止微小浮点误差出现负滑点。
    """
    @property
    def slippage_per_share(self) -> float:
        if self.side == Side.BUY:
            return max(0.0, self.vwap_price - self.top_price)
        return max(0.0, self.top_price - self.vwap_price)


# 检测到的套利机会（Arbitrage Opportunity）
class ArbOpportunity(BaseModel):
    strategy: str = Field(..., description="策略标识，如 binary_long / negrisk_long_all_yes / logical_implication")
    title: str
    legs: list[TradeLeg]
    shares: float = Field(..., gt=0.0, description="L2 深度优化后的最优组合份数")
    capital_required_usd: float = Field(..., gt=0.0, description="执行该套利需要占用的本金（USDC）")
    guaranteed_payout_usd: float = Field(..., gt=0.0, description="最坏情况下的确定性回款（USDC）")
    total_fee_usd: float = Field(default=0.0, ge=0.0, description="所有腿的交易手续费总和")
    gas_usd: float = Field(default=0.0, ge=0.0, description="链上操作（如 Split/Merge）估算 Gas 费")
    net_profit_usd: float = Field(..., description="扣除滑点、手续费和 Gas 后的保底净利润")
    roi: float = Field(..., description="单次资金收益率 = 净利润 / 占用本金")
    naive_top_profit_per_share: float = Field(
        default=0.0,
        description="仅按卖一/买一估算的单份毛利润（用于和真实 L2 利润对比，揭示滑点假象）",
    )
    days_to_resolution: float | None = Field(default=None, description="距离事件结算的剩余天数")
    annualized_apy: float | None = Field(default=None, description="按资金占用时间折算的年化收益率")
    can_instant_merge: bool = Field(
        default=False,
        description="是否支持通过 CTF Merge/Split 即时回笼资金，无需锁仓等到期",
    )
    warnings: list[str] = Field(default_factory=list, description="策略风险提示（如规则风险、深度薄等）")
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # 每份合约的保底净利润
    @property
    def net_profit_per_share(self) -> float:
        return self.net_profit_usd / self.shares if self.shares > 0 else 0.0


# 某一时间点的多代币盘口快照，用于回放与测试
class MarketSnapshot(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    books: dict[str, OrderBook] = Field(default_factory=dict)
