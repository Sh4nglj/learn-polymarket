"""
L2 订单簿逐档撮合器（Orderbook Matcher）与最优套利规模求解器。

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


# 单条订单在 L2 盘口模拟撮合后的成交结果
@dataclass(frozen=True)
class FillResult:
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

    # 是否完全满足了请求份数（无流动性不足截断）
    @property
    def is_complete(self) -> bool:
        return self.filled_shares + 1e-9 >= self.requested_shares

    # 买入时的实际总花费（成交额 + 手续费）
    @property
    def total_cost_with_fee(self) -> float:
        return self.total_notional_usd + self.fee_usd

    # 卖出时的实际净回款（成交额 - 手续费）
    @property
    def net_proceeds_after_fee(self) -> float:
        return self.total_notional_usd - self.fee_usd


"""
在 L2 订单簿上模拟一笔主动吃单（Taker / Market Order）。

- BUY（主动买入）：从卖盘 asks[0] 开始，由低价向高价逐档吃单。
- SELL（主动卖出）：从买盘 bids[0] 开始，由高价向低价逐档吃单。
"""
def simulate_market_order(
    book: OrderBook,
    side: Side,
    shares: float,
    fee_model: FeeModel | None = None,
) -> FillResult:
    if shares <= 0:
        raise ValueError("shares 必须大于 0")

    fees = fee_model or FeeModel()
    levels: list[PriceLevel] = book.asks if side == Side.BUY else book.bids
    if not levels:
        # 盘口为空，返回全 0 的空成交报告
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

    remaining = shares  # 还需要买/卖的剩余份数
    filled = 0.0        # 已经吃到的累计份数
    notional = 0.0      # 累计成交名义金额（美元）
    total_fee = 0.0     # 累计手续费
    levels_used = 0     # 穿透了多少个价格档位
    worst_price = levels[0].price

    # 从最优价档位开始逐档推进（levels 已预先按最优价排在索引 0）
    for lv in levels:
        # 1e-12 是极小浮点容差：避免计算残留导致多循环一轮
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


"""
求解“同时买入多条腿”套利组合的最大可盈利份数 Q*。

适用场景：
- 单市场买齐套利：买入 YES + 买入 NO，target_payout = $1.00
- NegRisk 全买套利：买入全部 N 个 YES_i，target_payout = $1.00
- 跨市场逻辑套利（A => B）：买入 YES(B) + 买入 NO(A)，最低保底赔付 target_payout = $1.00

算法直觉（边际分析）：
维护每条腿在卖盘 asks 上的指针 idx[i] 与当前档位剩余量 rem[i]。
只要 边际总花费 + min_edge_per_share < target_payout_per_share，就同步吃下最薄那条腿的剩余量（木桶效应），
直到边际无利可图或某条腿盘口被吃空，最后对每条腿模拟完整吃单得出精确 VWAP 与手续费。
"""
def max_profitable_shares_for_buy_bundle(
    books: list[OrderBook],
    target_payout_per_share: float = 1.0,
    fee_model: FeeModel | None = None,
    min_edge_per_share: float = 0.0,
    max_shares: float | None = None,
) -> tuple[float, list[FillResult]]:
    if not books or any(not b.asks for b in books):
        return 0.0, []

    fees = fee_model or FeeModel()
    idx = [0] * len(books)
    rem = [b.asks[0].size for b in books]

    optimal_shares = 0.0

    while True:
        # 只要有任何一条腿的卖盘耗尽，就无法继续配对买齐
        if any(idx[i] >= len(books[i].asks) for i in range(len(books))):
            break

        # 计算再多买 1 套组合的边际总成本（含吃单手续费）
        marginal_cost = 0.0
        for i, b in enumerate(books):
            price = b.asks[idx[i]].price
            marginal_cost += price + fees.fee_per_share(price)

        # 边际净利润 <= 门槛时立即停止，保证总利润达到全局最大
        if marginal_cost + min_edge_per_share >= target_payout_per_share - 1e-12:
            break

        step = min(rem)
        if max_shares is not None:
            left_cap = max_shares - optimal_shares
            if left_cap <= 1e-12:
                break
            step = min(step, left_cap)

        optimal_shares += step

        # 扣减各腿余量，耗尽（<= 1e-12）的腿将指针推进到下一档并补满新档位挂单量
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


"""
求解“先铸造（Split）再同时卖出多条腿”套利组合的最大可盈利份数 Q*。

适用场景：
- 单市场铸造拆卖：花 $1.00 Split 成 1 YES + 1 NO，立即分别卖给 YES/NO 买盘，
  只要 边际净回款 = sum(买盘价 - 手续费) > $1.00 + min_edge 就能盈利。
- NegRisk 溢价拆卖：全部 N 个选项的买一价之和 > $1.00 时，铸造全套后全卖出。
"""
def max_profitable_shares_for_sell_bundle(
    books: list[OrderBook],
    mint_cost_per_share: float = 1.0,
    fee_model: FeeModel | None = None,
    min_edge_per_share: float = 0.0,
    max_shares: float | None = None,
) -> tuple[float, list[FillResult]]:
    # 卖出方向（Split & Sell）逻辑与买入对称，改为盯住各腿的买盘 bids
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

        # 只有边际回款高于 $1.00 铸造成本 + 安全边际，才继续卖出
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


"""
将互补代币（如 YES 与 NO）的两个订单簿合成为主代币的“有效合成订单簿”（Effective / Mirror Orderbook）。

核心经济等价关系（见第 01 课）：
- 想买主代币（消耗主代币 Asks）：既可以直接吃主代币卖盘 `primary.asks @ p`，
  也可以与互补代币的买盘 `complement.bids @ q` 凑齐 $1.00 铸造（Split），等价于以 `1 - q` 买到主代币。
- 想卖主代币（消耗主代币 Bids）：既可以直接卖给主代币买盘 `primary.bids @ p`，
  也可以吃掉互补代币的卖盘 `complement.asks @ q` 后合并（Merge）换回 $1.00，等价于以 `1 - q` 卖掉主代币。

本函数为纯只读计算，不修改传入的原始 OrderBook，并将同价位（保留 6 位小数）的原始深度与镜像深度相加合并。
"""
def build_effective_orderbook(
    primary_book: OrderBook,
    complement_book: OrderBook,
) -> OrderBook:
    merged_bids: dict[float, float] = {}
    merged_asks: dict[float, float] = {}

    # 1. 保留主代币自身的买盘与卖盘深度
    for lv in primary_book.bids:
        p = round(lv.price, 6)
        merged_bids[p] = merged_bids.get(p, 0.0) + lv.size
    for lv in primary_book.asks:
        p = round(lv.price, 6)
        merged_asks[p] = merged_asks.get(p, 0.0) + lv.size

    # 2. 叠加互补代币的镜像深度：NO 卖盘 @ q -> 等价 YES 买盘 @ (1 - q)；NO 买盘 @ q -> 等价 YES 卖盘 @ (1 - q)
    for lv in complement_book.asks:
        mirrored_price = round(1.0 - lv.price, 6)
        if 0.0 <= mirrored_price <= 1.0:
            merged_bids[mirrored_price] = merged_bids.get(mirrored_price, 0.0) + lv.size

    for lv in complement_book.bids:
        mirrored_price = round(1.0 - lv.price, 6)
        if 0.0 <= mirrored_price <= 1.0:
            merged_asks[mirrored_price] = merged_asks.get(mirrored_price, 0.0) + lv.size

    # 3. 构造新的 OrderBook，由 Pydantic field_validator 自动完成降序买盘 / 升序卖盘排序
    return OrderBook(
        token_id=primary_book.token_id,
        bids=[PriceLevel(price=p, size=s) for p, s in merged_bids.items() if s > 0],
        asks=[PriceLevel(price=p, size=s) for p, s in merged_asks.items() if s > 0],
        timestamp=max(primary_book.timestamp, complement_book.timestamp),
    )
