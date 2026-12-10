"""L2 订单簿逐档撮合器（Orderbook Matcher）与最优套利规模求解器。

核心知识点（解决新手最大的“纸面幻觉”）：
1. 看卖一价（Top-of-Book）算出 `YES + NO = $0.97` 时，可能卖一档只有 5 份（$4.85）；
   你想买 500 份时，必须一路往后吃更贵的挂单，最终平均成交价（VWAP）可能涨到 $1.02，直接套利变亏损！
2. 本模块实现【多盘口同步逐档推进算法（Multi-Book Level Sweep）】：
   同时盯着所有腿的当前档位，每次推进“最薄的那一条腿”的可成交量，
   只要这一小批的边际收益 > 0 就吃下，一旦边际收益转负立即停手，精准求出净利润最大化的最优份数 Q*。
"""

from __future__ import annotations

from dataclasses import dataclass

from polyarb.engine.fees import FeeModel
from polyarb.models import OrderBook, PriceLevel, Side


@dataclass(frozen=True)
class FillResult:
    """单条订单在 L2 盘口模拟撮合后的成交结果。"""

    token_id: str
    side: Side
    requested_shares: float
    filled_shares: float
    total_notional_usd: float  # 不含手续费的成交总额
    vwap: float                # 成交量加权平均价（Volume-Weighted Average Price）
    top_price: float           # 吃单前的盘口最优价（买单为卖一，卖单为买一）
    worst_price: float         # 吃到的最差一档价格
    levels_consumed: int       # 穿透了多少个价格档位
    fee_usd: float             # 累计交易手续费

    @property
    def is_complete(self) -> bool:
        """是否完全满足了请求份数（无流动性不足截断）。"""
        return self.filled_shares + 1e-9 >= self.requested_shares

    @property
    def total_cost_with_fee(self) -> float:
        """买入时的实际总花费（成交额 + 手续费）。"""
        return self.total_notional_usd + self.fee_usd

    @property
    def net_proceeds_after_fee(self) -> float:
        """卖出时的实际净回款（成交额 - 手续费）。"""
        return self.total_notional_usd - self.fee_usd


def simulate_market_order(
    book: OrderBook,
    side: Side,
    shares: float,
    fee_model: FeeModel | None = None,
) -> FillResult:
    """在 L2 订单簿上模拟一笔主动吃单（Taker / Market Order）。

    - BUY（主动买入）：从卖盘 asks[0] 开始，由低价向高价逐档吃单。
    - SELL（主动卖出）：从买盘 bids[0] 开始，由高价向低价逐档吃单。
    """
    if shares <= 0:
        raise ValueError("shares 必须大于 0")

    fees = fee_model or FeeModel()
    levels: list[PriceLevel] = book.asks if side == Side.BUY else book.bids
    if not levels:
        return FillResult(
            token_id=book.token_id,
            side=side,
            requested_shares=shares,
            filled_shares=0.0,
            total_notional_usd=0.0,
            vwap=0.0,
            top_price=0.0,
            worst_price=0.0,
            levels_consumed=0,
            fee_usd=0.0,
        )

    remaining = shares
    filled = 0.0
    notional = 0.0
    total_fee = 0.0
    levels_used = 0
    worst_price = levels[0].price

    for lv in levels:
        if remaining <= 1e-12:
            break
        take = min(remaining, lv.size)
        filled += take
        notional += take * lv.price
        total_fee += fees.total_fee(lv.price, take)
        remaining -= take
        levels_used += 1
        worst_price = lv.price

    vwap = notional / filled if filled > 0 else 0.0
    return FillResult(
        token_id=book.token_id,
        side=side,
        requested_shares=shares,
        filled_shares=filled,
        total_notional_usd=notional,
        vwap=vwap,
        top_price=levels[0].price,
        worst_price=worst_price,
        levels_consumed=levels_used,
        fee_usd=total_fee,
    )


def max_profitable_shares_for_buy_bundle(
    books: list[OrderBook],
    target_payout_per_share: float = 1.0,
    fee_model: FeeModel | None = None,
    min_edge_per_share: float = 0.0,
    max_shares: float | None = None,
) -> tuple[float, list[FillResult]]:
    """求解“同时买入多条腿”套利组合的最大可盈利份数 Q*。

    适用场景：
    - 单市场买齐套利：买入 YES + 买入 NO，target_payout = $1.00
    - NegRisk 全买套利：买入全部 N 个 YES_i，target_payout = $1.00
    - 跨市场逻辑套利（A => B）：买入 YES(B) + 买入 NO(A)，最低保底赔付 target_payout = $1.00

    算法直觉（边际分析）：
    维护每条腿在卖盘 asks 上的指针与当前档位剩余量。
    每次检查“再多买 1 份组合”的边际总花费 = sum(当前各腿卖价 + 单份手续费)。
    只要 边际总花费 + min_edge_per_share < target_payout_per_share，就说明还能继续赚钱，
    于是同步吃下所有腿当前档位中的最小剩余量 delta，直到边际无利可图或某条腿盘口被吃空。
    """
    if not books or any(not b.asks for b in books):
        return 0.0, []

    fees = fee_model or FeeModel()
    # 为每条腿维护当前指针和该档位剩余可买份数
    idx = [0] * len(books)
    rem = [b.asks[0].size for b in books]

    optimal_shares = 0.0

    while True:
        # 只要有任何一条腿的卖盘耗尽，就无法继续配对买齐
        if any(idx[i] >= len(books[i].asks) for i in range(len(books))):
            break

        # 计算当前这一批的边际单份总成本（含吃单手续费）
        marginal_cost = 0.0
        for i, b in enumerate(books):
            price = b.asks[idx[i]].price
            marginal_cost += price + fees.fee_per_share(price)

        # 边际净利润 <= 门槛时立即停止，保证总利润达到全局最大
        if marginal_cost + min_edge_per_share >= target_payout_per_share - 1e-12:
            break

        # 木桶效应：本轮同步最多只能吃下最薄那条腿的剩余量
        step = min(rem)
        if max_shares is not None:
            left_cap = max_shares - optimal_shares
            if left_cap <= 1e-12:
                break
            step = min(step, left_cap)

        optimal_shares += step

        # 扣减各腿余量，耗尽的腿推进到下一档
        for i, b in enumerate(books):
            rem[i] -= step
            if rem[i] <= 1e-12:
                idx[i] += 1
                if idx[i] < len(b.asks):
                    rem[i] = b.asks[idx[i]].size

    if optimal_shares <= 1e-12:
        return 0.0, []

    fills = [simulate_market_order(b, Side.BUY, optimal_shares, fees) for b in books]
    return optimal_shares, fills


def max_profitable_shares_for_sell_bundle(
    books: list[OrderBook],
    mint_cost_per_share: float = 1.0,
    fee_model: FeeModel | None = None,
    min_edge_per_share: float = 0.0,
    max_shares: float | None = None,
) -> tuple[float, list[FillResult]]:
    """求解“先铸造（Split）再同时卖出多条腿”套利组合的最大可盈利份数 Q*。

    适用场景：
    - 单市场铸造拆卖：花 $1.00 Split 成 1 YES + 1 NO，立即分别卖给 YES/NO 买盘，
      只要 边际净回款 = sum(买盘价 - 手续费) > $1.00 + min_edge 就能盈利。
    - NegRisk 溢价拆卖：全部 N 个选项的买一价之和 > $1.00 时，铸造全套后全卖出。
    """
    if not books or any(not b.bids for b in books):
        return 0.0, []

    fees = fee_model or FeeModel()
    idx = [0] * len(books)
    rem = [b.bids[0].size for b in books]

    optimal_shares = 0.0

    while True:
        if any(idx[i] >= len(books[i].bids) for i in range(len(books))):
            break

        # 边际单份净回款（卖盘出价 - 手续费）
        marginal_proceeds = 0.0
        for i, b in enumerate(books):
            price = b.bids[idx[i]].price
            marginal_proceeds += price - fees.fee_per_share(price)

        if marginal_proceeds - min_edge_per_share <= mint_cost_per_share + 1e-12:
            break

        step = min(rem)
        if max_shares is not None:
            left_cap = max_shares - optimal_shares
            if left_cap <= 1e-12:
                break
            step = min(step, left_cap)

        optimal_shares += step

        for i, b in enumerate(books):
            rem[i] -= step
            if rem[i] <= 1e-12:
                idx[i] += 1
                if idx[i] < len(b.bids):
                    rem[i] = b.bids[idx[i]].size

    if optimal_shares <= 1e-12:
        return 0.0, []

    fills = [simulate_market_order(b, Side.SELL, optimal_shares, fees) for b in books]
    return optimal_shares, fills
