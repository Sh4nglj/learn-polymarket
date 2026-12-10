# 练手关卡自动判题测试集（运行 `uv run pytest exercises/` 验收你的代码）

from __future__ import annotations

import pytest

from exercises.ex01_orderbook_vwap import compute_buy_vwap, sort_orderbook_levels
from exercises.ex02_binary_arb import solve_binary_long_arb
from exercises.ex03_negrisk_arb import solve_negrisk_top_arb
from exercises.ex04_logical_arb import detect_implication_violation
from exercises.ex05_leg_risk_ev import evaluate_leg_risk_ev
from exercises.ex06_kelly_sizing import compute_fractional_kelly_stake
from exercises.ex07_orderbook_delta import MiniOrderBookStore


def test_ex01_sort_and_vwap() -> None:
    bids, asks = sort_orderbook_levels(
        raw_bids=[(0.40, 50), (0.45, 30), (0.42, 0)],
        raw_asks=[(0.55, 100), (0.46, 40), (0.49, 60)],
    )
    assert bids == [(0.45, 30), (0.40, 50)]
    assert asks == [(0.46, 40), (0.49, 60), (0.55, 100)]

    filled, vwap, slip = compute_buy_vwap(asks, shares=100)
    assert filled == pytest.approx(100.0)
    # 40*0.46 + 60*0.49 = 18.4 + 29.4 = 47.8 -> vwap = 0.478
    assert vwap == pytest.approx(0.478)
    assert slip == pytest.approx(0.018)


def test_ex02_binary_long_arb() -> None:
    yes_asks = [(0.45, 40.0), (0.48, 60.0), (0.54, 100.0)]
    no_asks = [(0.50, 50.0), (0.51, 50.0), (0.55, 100.0)]
    shares, profit = solve_binary_long_arb(yes_asks, no_asks, gas_usd=0.02)
    assert shares == pytest.approx(100.0)
    assert profit == pytest.approx(2.68)

    # 无套利盘口应返回 (0, 0)
    assert solve_binary_long_arb([(0.52, 50.0)], [(0.50, 50.0)]) == (0.0, 0.0)


def test_ex03_negrisk_arb() -> None:
    top_asks = [(0.42, 100.0), (0.28, 80.0), (0.17, 25.0), (0.08, 120.0)]
    # 穷尽市场：被 25 份卡住，每份赚 0.05 -> 1.25 - 0.02 = 1.23
    shares, profit = solve_negrisk_top_arb(top_asks, is_exhaustive=True, gas_usd=0.02)
    assert shares == pytest.approx(25.0)
    assert profit == pytest.approx(1.23)

    # 非穷尽市场必须安全拦截！
    assert solve_negrisk_top_arb(top_asks, is_exhaustive=False, gas_usd=0.02) == (0.0, 0.0)


def test_ex04_logical_implication() -> None:
    res = detect_implication_violation(strict_no_ask=0.55, broad_yes_ask=0.41, shares=100.0)
    assert res["has_arb"] is True
    assert res["cost_per_share"] == pytest.approx(0.96)
    assert res["min_profit_usd"] == pytest.approx(4.0)
    assert res["bonus_profit_usd"] == pytest.approx(104.0)

    no_arb = detect_implication_violation(strict_no_ask=0.60, broad_yes_ask=0.45, shares=100.0)
    assert no_arb["has_arb"] is False
    assert no_arb["min_profit_usd"] == 0.0


def test_ex05_leg_risk_ev() -> None:
    # 4 腿 NegRisk，每条额外腿 15% 失手率 -> 成功率 0.85^3 = 0.614125
    prob, ev, ok = evaluate_leg_risk_ev(
        num_legs=4,
        miss_prob_per_extra_leg=0.15,
        profit_if_all_filled=1.25,
        loss_if_unwound=3.00,
    )
    assert prob == pytest.approx(0.85**3)
    assert ev == pytest.approx(0.85**3 * 1.25 - (1 - 0.85**3) * 3.00)
    assert ok is False


def test_ex06_kelly_sizing() -> None:
    ev, full_k, stake = compute_fractional_kelly_stake(
        true_prob=0.65,
        market_ask=0.55,
        bankroll_usd=1000.0,
        kelly_fraction=0.5,
    )
    assert ev == pytest.approx(0.10)
    assert full_k == pytest.approx(0.10 / 0.45)
    assert stake == pytest.approx(1000.0 * (0.10 / 0.45) * 0.5)

    # 负期望时仓位必须为 0
    ev2, full_k2, stake2 = compute_fractional_kelly_stake(0.50, 0.55, 1000.0)
    assert ev2 < 0
    assert full_k2 == 0.0
    assert stake2 == 0.0


def test_ex07_orderbook_delta_state_machine() -> None:
    store = MiniOrderBookStore()

    # 1. 心跳文本与非法 JSON 必须安全忽略
    assert store.apply_ws_message("PONG") == []
    assert store.apply_ws_message("{invalid json") == []

    # 2. 全量快照：自动过滤 size=0 脏数据并按买盘降序 / 卖盘升序排列
    touched = store.apply_ws_message(
        {
            "event_type": "book",
            "asset_id": "tok_yes",
            "bids": [{"price": "0.40", "size": "50"}, {"price": "0.45", "size": "30"}, {"price": "0.42", "size": "0"}],
            "asks": [{"price": "0.52", "size": "80"}, {"price": "0.48", "size": "40"}],
        }
    )
    assert touched == ["tok_yes"]
    assert store.books["tok_yes"]["bids"] == [(0.45, 30.0), (0.40, 50.0)]
    assert store.books["tok_yes"]["asks"] == [(0.48, 40.0), (0.52, 80.0)]

    # 3. 增量更新：插入更优卖一、更新同价位挂单、size=0 删档，并兼容批量列表与去重保序
    touched2 = store.apply_ws_message(
        [
            {
                "event_type": "price_change",
                "price_changes": [
                    {"asset_id": "tok_yes", "side": "SELL", "price": "0.46", "size": "25"},
                    {"asset_id": "tok_yes", "side": "BUY", "price": "0.45", "size": "0"},
                    {"asset_id": "tok_no", "side": "SELL", "price": "0.53", "size": "60"},
                ],
            },
            {
                "event_type": "price_change",
                "asset_id": "tok_yes",
                "changes": [{"side": "SELL", "price": "0.48", "size": "15"}],
            },
        ]
    )
    assert touched2 == ["tok_yes", "tok_no"]
    assert store.books["tok_yes"]["bids"] == [(0.40, 50.0)]
    assert store.books["tok_yes"]["asks"] == [(0.46, 25.0), (0.48, 15.0), (0.52, 80.0)]
    assert store.books["tok_no"]["asks"] == [(0.53, 60.0)]
