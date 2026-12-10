"""
交易费率模型（Fee Model）与资金年化收益率（APY）计算。

新手常忽略的两大隐形成本：
1. 显性成本：交易所吃单手续费（Taker Fee） + Polygon 链上 Split/Merge/Redeem 的 Gas 费。
2. 隐性成本：资金时间成本（Time Value of Money / Opportunity Cost）。
   如果一个套利锁仓 180 天只赚 1.5%，折合年化只有 ~3%，不如直接把 USDC 放无风险国债！
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


# 费率计算模式
class FeeMode(str, Enum):
    ZERO = "zero"  # 零交易手续费（Polymarket 多数传统事件市场）
    FLAT_BPS = "flat_bps"  # 固定基点费率（1 bps = 0.01% = 0.0001）
    POLYMARKET_QUADRATIC = "polymarket_quadratic"  # 动态抛物线费率：在 p=0.5 附近费率最高，接近 0/1 时趋近于 0


# 可配置的费用模型，覆盖交易吃单费与链上 Gas 费
class FeeModel(BaseModel):
    mode: FeeMode = FeeMode.ZERO
    flat_bps: float = Field(default=0.0, ge=0.0, description="固定基点费率（例如 20 表示 0.20%）")
    quadratic_rate: float = Field(
        default=0.02,
        ge=0.0,
        description="抛物线模式系数：单份费用 = quadratic_rate * p * (1 - p)，在 p=0.5 时单份最高为 0.25 * rate",
    )
    gas_usd_per_arb: float = Field(
        default=0.0,
        ge=0.0,
        description="单次套利若涉及链上 CTF Split/Merge 时的估算 Polygon Gas 成本（USDC）",
    )

    # 计算在指定价格成交 1 份合约时产生的手续费（USDC/份）
    def fee_per_share(self, price: float) -> float:
        if self.mode == FeeMode.ZERO:
            return 0.0
        if self.mode == FeeMode.FLAT_BPS:
            # 固定基点按成交名义金额比例收取：price * (flat_bps / 10000)，10_000 下划线仅为方便阅读数字
            return price * (self.flat_bps / 10_000.0)
        if self.mode == FeeMode.POLYMARKET_QUADRATIC:
            # 预测市场特色动态费率：p*(1-p) 在 p=0.5（不确定性最大）时最大，在 p=0.99 时极小，避免扼杀高概率尾部流动性
            return self.quadratic_rate * price * (1.0 - price)
        raise ValueError(f"Unsupported fee mode: {self.mode}")

    # 计算以 price 成交 shares 份时的总手续费（USDC）
    def total_fee(self, price: float, shares: float) -> float:
        return self.fee_per_share(price) * shares


"""
将单次锁仓收益率（ROI）折算为年化收益率（APR / APY）。

参数：
- roi: 单次收益率（例如赚 2% 则传入 0.02）
- days: 资金锁定天数（例如距离事件结算还有 30 天）
- compound: False 返回简单年化 APR = roi * (365 / days)；
            True 返回复利年化 APY = (1 + roi)^(365 / days) - 1。

若 days <= 0，无法换算年化，返回 None。
"""
def annualize_return(roi: float, days: float, compound: bool = False) -> float | None:
    if days <= 0:
        return None
    if not compound:
        # 简单年化直接按天数等比例放大到一年 365 天（不计复投）
        return roi * (365.0 / days)
    # 防止极端亏损（亏超 100%）导致底数 (1 + roi) <= 0，进而让指数幂运算报错或得出复数
    if 1.0 + roi <= 0:
        return -1.0
    # ** 是 Python 的幂运算符号，等价于数学里的次方
    return (1.0 + roi) ** (365.0 / days) - 1.0
