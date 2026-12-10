# 测试订单簿排序、增量更新、费率模型与 L2 多盘口最优规模求解器

from __future__ import annotations

import pytest

from polyarb.engine import (
    FeeMode,
    FeeModel,
    annualize_return,
    build_effective_orderbook,
    max_profitable_shares_for_buy_bundle,
    max_profitable_shares_for_sell_bundle,
    simulate_market_order,
)
from polyarb.models import OrderBook, Side


def test_orderbook_forces_best_first_sorting() -> None:
    book = OrderBook.from_raw_levels(
        token_id="t1",
        raw_bids=[{"price": "0.30", "size": "10"}, {"price": "0.45", "size": "20"}, {"price": "0.40", "size": "0"}],
        raw_asks=[{"price": "0.60", "size": "10"}, {"price": "0.48", "size": "25"}],
    )
    assert book.best_bid == pytest.approx(0.45)
    assert book.best_ask == pytest.approx(0.48)
    assert book.spread == pytest.approx(0.03)
    assert len(book.bids) == 2


def test_orderbook_apply_delta_insert_update_delete() -> None:
    book = OrderBook.from_raw_levels(
        token_id="t1",
        raw_bids=[{"price": 0.45, "size": 50}],
        raw_asks=[{"price": 0.50, "size": 50}],
    )
    # 插入更优卖一价
    book.apply_delta(Side.SELL, 0.47, 30)
    assert book.best_ask == pytest.approx(0.47)
    # size=0 删除该档位
    book.apply_delta(Side.SELL, 0.47, 0)
    assert book.best_ask == pytest.approx(0.50)


def test_simulate_market_order_vwap_and_partial_fill() -> None:
    book = OrderBook.from_raw_levels(
        token_id="t1",
        raw_bids=[],
        raw_asks=[{"price": 0.45, "size": 40}, {"price": 0.48, "size": 60}],
    )
    fill = simulate_market_order(book, Side.BUY, 80)
    assert fill.is_complete
    assert fill.levels_consumed == 2
    assert fill.vwap == pytest.approx((40 * 0.45 + 40 * 0.48) / 80)

    # 超出盘口深度时只能部分成交
    over = simulate_market_order(book, Side.BUY, 150)
    assert not over.is_complete
    assert over.filled_shares == pytest.approx(100.0)


def test_fee_models_and_annualize() -> None:
    quad = FeeModel(mode=FeeMode.POLYMARKET_QUADRATIC, quadratic_rate=0.04)
    # 在 p=0.5 处费率达到峰值，在 p=0.99 处极小
    assert quad.fee_per_share(0.5) == pytest.approx(0.01)
    assert quad.fee_per_share(0.99) < quad.fee_per_share(0.5) * 0.1

    flat = FeeModel(mode=FeeMode.FLAT_BPS, flat_bps=20.0)
    assert flat.fee_per_share(0.5) == pytest.approx(0.001)

    assert annualize_return(0.02, 73.0, compound=False) == pytest.approx(0.10)
    assert annualize_return(0.02, 0.0) is None


def test_multi_book_buy_and_sell_bundle_sweep() -> None:
    yes = OrderBook.from_raw_levels(
        token_id="y",
        raw_bids=[{"price": 0.64, "size": 80}, {"price": 0.60, "size": 100}],
        raw_asks=[{"price": 0.45, "size": 40}, {"price": 0.48, "size": 60}, {"price": 0.54, "size": 100}],
    )
    no = OrderBook.from_raw_levels(
        token_id="n",
        raw_bids=[{"price": 0.40, "size": 60}, {"price": 0.38, "size": 100}],
        raw_asks=[{"price": 0.50, "size": 50}, {"price": 0.51, "size": 50}, {"price": 0.55, "size": 100}],
    )
    buy_q, buy_fills = max_profitable_shares_for_buy_bundle([yes, no], target_payout_per_share=1.0)
    assert buy_q == pytest.approx(100.0)
    gross_buy_profit = 100.0 - sum(f.total_notional_usd for f in buy_fills)
    assert gross_buy_profit == pytest.approx(2.70)

    sell_q, sell_fills = max_profitable_shares_for_sell_bundle([yes, no], mint_cost_per_share=1.0)
    assert sell_q == pytest.approx(80.0)
    gross_sell_profit = sum(f.total_notional_usd for f in sell_fills) - 80.0
    assert gross_sell_profit == pytest.approx(2.80)


def test_build_effective_orderbook_mirrors_and_merges_levels() -> None:
    yes = OrderBook.from_raw_levels(
        token_id="tok_yes",
        raw_bids=[{"price": 0.44, "size": 30}],
        raw_asks=[{"price": 0.48, "size": 40}, {"price": 0.52, "size": 50}],
    )
    no = OrderBook.from_raw_levels(
        token_id="tok_no",
        # NO bid @ 0.52 -> 镜像 YES ask @ 0.48（与原 0.48 合并为 65 份）；NO bid @ 0.54 -> 镜像 YES ask @ 0.46（成为新卖一）
        raw_bids=[{"price": 0.54, "size": 20}, {"price": 0.52, "size": 25}],
        # NO ask @ 0.55 -> 镜像 YES bid @ 0.45（成为新买一）
        raw_asks=[{"price": 0.55, "size": 35}],
    )
    effective = build_effective_orderbook(yes, no)

    assert effective.token_id == "tok_yes"
    assert effective.best_bid == pytest.approx(0.45)
    assert effective.best_ask == pytest.approx(0.46)
    assert [(lv.price, lv.size) for lv in effective.asks] == [
        (0.46, 20.0),
        (0.48, 65.0),
        (0.52, 50.0),
    ]
    assert [(lv.price, lv.size) for lv in effective.bids] == [
        (0.45, 35.0),
        (0.44, 30.0),
    ]
    # 纯只读验证：不得修改原始盘口对象
    assert yes.best_ask == pytest.approx(0.48)
    assert no.best_bid == pytest.approx(0.54)
