# 模拟撮合、费率、单腿风险与纸面交易引擎

from polyarb.engine.fees import FeeModel, FeeMode, annualize_return
from polyarb.engine.leg_risk import LegRiskConfig, LegRiskOutcome, MonteCarloSummary, run_leg_risk_monte_carlo, simulate_leg_risk_execution
from polyarb.engine.matcher import (
    FillResult,
    build_effective_orderbook,
    max_profitable_shares_for_buy_bundle,
    max_profitable_shares_for_sell_bundle,
    simulate_market_order,
)
from polyarb.engine.paper import PaperAccount, PaperReport, PaperTradeRecord, ReplayEngine

__all__ = [
    "FeeModel",
    "FeeMode",
    "annualize_return",
    "FillResult",
    "build_effective_orderbook",
    "simulate_market_order",
    "max_profitable_shares_for_buy_bundle",
    "max_profitable_shares_for_sell_bundle",
    "LegRiskConfig",
    "LegRiskOutcome",
    "MonteCarloSummary",
    "simulate_leg_risk_execution",
    "run_leg_risk_monte_carlo",
    "PaperAccount",
    "PaperReport",
    "PaperTradeRecord",
    "ReplayEngine",
]
