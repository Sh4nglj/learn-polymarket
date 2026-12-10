# 测试单市场、NegRisk、跨市场逻辑套利以及凯利/做市模块

from __future__ import annotations

import pytest

from polyarb.engine import FeeMode, FeeModel, LegRiskConfig, run_leg_risk_monte_carlo
from polyarb.fixtures import load_offline_dataset
from polyarb.models import BinaryMarket, NegRiskEvent, OrderBook
from polyarb.strategies import (
    compute_skewed_quotes,
    detect_logical_arbs,
    detect_negrisk_long_all_yes,
    detect_negrisk_short_all_yes,
    kelly_binary_bet,
    scan_binary_markets,
    scan_negrisk_events,
    simulate_inventory_skew_market_maker,
    simulate_naive_market_maker,
)


def test_offline_binary_strategies_match_hand_calculation() -> None:
    ds = load_offline_dataset()
    fees = FeeModel(mode=FeeMode.ZERO, gas_usd_per_arb=0.02)
    opps = scan_binary_markets(ds.binary_markets, ds.books, fee_model=fees, now=ds.timestamp)
    by_strat = {o.strategy: o for o in opps}

    assert "binary_long" in by_strat
    assert by_strat["binary_long"].shares == pytest.approx(100.0)
    assert by_strat["binary_long"].net_profit_usd == pytest.approx(2.68)

    assert "binary_short_split" in by_strat
    assert by_strat["binary_short_split"].shares == pytest.approx(80.0)
    assert by_strat["binary_short_split"].net_profit_usd == pytest.approx(2.78)


def test_offline_negrisk_bottleneck_and_non_exhaustive_warning() -> None:
    ds = load_offline_dataset()
    fees = FeeModel(mode=FeeMode.ZERO, gas_usd_per_arb=0.02)
    opps = scan_negrisk_events(ds.negrisk_events, ds.books, fee_model=fees, now=ds.timestamp)
    assert len(opps) == 1
    opp = opps[0]
    assert opp.strategy == "negrisk_long_all_yes"
    # 受 Gamma 卖一 25 份卡住
    assert opp.shares == pytest.approx(25.0)
    assert opp.net_profit_usd == pytest.approx(25.0 * 0.05 - 0.02)

    # 非穷尽事件必须附带高危警告
    non_exh = ds.negrisk_events[0].model_copy(update={"is_exhaustive": False})
    opp_warn = detect_negrisk_long_all_yes(non_exh, ds.books, fee_model=fees, now=ds.timestamp)
    assert opp_warn is not None
    assert any("非穷尽" in w for w in opp_warn.warnings)


def test_negrisk_short_all_yes_via_buying_all_no() -> None:
    # 构造 3 选 1 溢价市场：NO 卖价合计 0.60 + 0.65 + 0.70 = 1.95 < 2.00（保底回款 N-1 = 2）
    mkts = [
        BinaryMarket(market_id=f"m{i}", question=f"Q{i}", yes_token_id=f"y{i}", no_token_id=f"n{i}", outcome_name=f"O{i}")
        for i in range(3)
    ]
    ev = NegRiskEvent(event_id="ev_over", title="Overpriced 3-way", markets=mkts, is_exhaustive=True)
    books = {
        "n0": OrderBook.from_raw_levels("n0", [], [{"price": 0.60, "size": 50}]),
        "n1": OrderBook.from_raw_levels("n1", [], [{"price": 0.65, "size": 40}]),
        "n2": OrderBook.from_raw_levels("n2", [], [{"price": 0.70, "size": 60}]),
    }
    opp = detect_negrisk_short_all_yes(ev, books)
    assert opp is not None
    assert opp.shares == pytest.approx(40.0)
    assert opp.net_profit_usd == pytest.approx(40.0 * (2.0 - 1.95))


def test_offline_logical_implication_and_mutual_exclusion() -> None:
    ds = load_offline_dataset()
    fees = FeeModel(mode=FeeMode.ZERO, gas_usd_per_arb=0.02)
    opps = detect_logical_arbs(ds.logical_rules, ds.markets_by_id, ds.books, fee_model=fees, now=ds.timestamp)
    strategies = {o.strategy: o for o in opps}

    assert "logical_implication" in strategies
    # 60*(1 - 0.96) + 20*(1 - 0.99) - 0.02 = 2.40 + 0.20 - 0.02 = 2.58
    assert strategies["logical_implication"].shares == pytest.approx(80.0)
    assert strategies["logical_implication"].net_profit_usd == pytest.approx(2.58)

    assert "logical_mutual_exclusion" in strategies
    # 50*(1 - 0.47 - 0.49) - 0.02 = 2.00 - 0.02 = 1.98
    assert strategies["logical_mutual_exclusion"].shares == pytest.approx(50.0)
    assert strategies["logical_mutual_exclusion"].net_profit_usd == pytest.approx(1.98)


def test_leg_risk_monte_carlo_reduces_ev() -> None:
    ds = load_offline_dataset()
    opps = scan_negrisk_events(ds.negrisk_events, ds.books, now=ds.timestamp)
    cfg = LegRiskConfig(enabled=True, miss_prob_per_extra_leg=0.20, recovery_mode="unwind", seed=123)
    summary = run_leg_risk_monte_carlo(opps[0], books=ds.books, config=cfg, trials=400)
    assert summary.expected_pnl_usd < summary.ideal_pnl_usd
    assert 0.0 < summary.success_rate < 1.0


def test_kelly_and_market_maker_sim() -> None:
    res = kelly_binary_bet(true_prob=0.65, market_ask_price=0.55, bankroll_usd=1000.0, kelly_multiplier=0.5)
    assert res.has_positive_edge
    assert res.full_kelly_fraction == pytest.approx(0.10 / 0.45)
    assert res.recommended_stake_usd == pytest.approx(1000.0 * (0.10 / 0.45) * 0.5)

    no_edge = kelly_binary_bet(true_prob=0.50, market_ask_price=0.55, bankroll_usd=1000.0)
    assert not no_edge.has_positive_edge
    assert no_edge.recommended_stake_usd == 0.0

    calm = simulate_naive_market_maker(informed_flow_prob=0.02, steps=300, seed=42)
    toxic = simulate_naive_market_maker(informed_flow_prob=0.25, steps=300, seed=42)
    assert calm.net_edge_usd > toxic.net_edge_usd
    assert toxic.adverse_selection_loss_usd > calm.adverse_selection_loss_usd
    assert calm.net_edge_usd + calm.inventory_drift_pnl_usd == pytest.approx(calm.mark_to_market_pnl_usd)


def test_inventory_skew_quotes_and_control() -> None:
    # 持有净多头时，整体下压报价中枢；持有净空头时，整体上抬报价中枢
    bid_long, ask_long = compute_skewed_quotes(fair_price=0.50, half_spread=0.02, inventory=100.0, skew_per_share=0.0005)
    assert bid_long == pytest.approx(0.43)
    assert ask_long == pytest.approx(0.47)

    bid_short, ask_short = compute_skewed_quotes(fair_price=0.50, half_spread=0.02, inventory=-100.0, skew_per_share=0.0005)
    assert bid_short == pytest.approx(0.53)
    assert ask_short == pytest.approx(0.57)

    # 同样随机种子下，启用库存偏斜应显著收窄期末净库存绝对值，且保持盯市盈亏恒等式成立
    naive = simulate_naive_market_maker(informed_flow_prob=0.10, steps=300, seed=42)
    skewed = simulate_inventory_skew_market_maker(
        informed_flow_prob=0.10,
        steps=300,
        seed=42,
        inventory_skew_per_share=0.0005,
    )
    assert abs(skewed.ending_inventory) < abs(naive.ending_inventory)
    assert skewed.net_edge_usd + skewed.inventory_drift_pnl_usd == pytest.approx(skewed.mark_to_market_pnl_usd)
