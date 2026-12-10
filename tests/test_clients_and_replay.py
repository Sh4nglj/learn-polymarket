"""测试客户端解析、WebSocket 状态机录制、JSONL 回放引擎与 CLI 端到端冒烟。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from polyarb.cli import app
from polyarb.clients.clob_ws import JsonlRecorder, LocalOrderBookStore
from polyarb.clients.gamma import parse_binary_market
from polyarb.engine import FeeModel, LegRiskConfig, PaperAccount, ReplayEngine
from polyarb.fixtures import DEFAULT_REPLAY_PATH, load_offline_dataset
from polyarb.models import OrderBook
from polyarb.strategies import detect_logical_arbs, scan_binary_markets


def test_gamma_parser_handles_json_encoded_strings() -> None:
    raw = {
        "id": "m123",
        "question": "Will X happen?",
        "outcomes": '["No", "Yes"]',
        "clobTokenIds": '["tok_no_1", "tok_yes_1"]',
        "endDate": "2027-01-01T00:00:00Z",
        "active": True,
        "closed": False,
    }
    mkt = parse_binary_market(raw)
    assert mkt is not None
    # 能根据 outcomes 顺序正确识别 YES 与 NO 对应的 token_id
    assert mkt.yes_token_id == "tok_yes_1"
    assert mkt.no_token_id == "tok_no_1"


def test_ws_store_and_recorder_roundtrip(tmp_path: Path) -> None:
    rec_path = tmp_path / "stream.jsonl"
    recorder = JsonlRecorder(rec_path)
    store = LocalOrderBookStore(recorder=recorder)

    store.apply_ws_message(
        {
            "event_type": "book",
            "asset_id": "tok_a",
            "bids": [{"price": "0.45", "size": "50"}],
            "asks": [{"price": "0.50", "size": "60"}],
        }
    )
    store.apply_ws_message(
        {
            "event_type": "price_change",
            "price_changes": [
                {"asset_id": "tok_a", "side": "SELL", "price": "0.47", "size": "30"},
                {"asset_id": "tok_a", "side": "SELL", "price": "0.50", "size": "0"},
            ],
        }
    )
    assert store.books["tok_a"].best_ask == pytest.approx(0.47)
    assert len(store.books["tok_a"].asks) == 1
    assert recorder.event_count == 3
    assert rec_path.exists()


def test_replay_engine_end_to_end() -> None:
    ds = load_offline_dataset()
    fees = FeeModel()
    account = PaperAccount(initial_cash_usd=1000.0, instant_merge=True, leg_risk=LegRiskConfig(enabled=False))

    def _scan(books: dict[str, OrderBook], ts: datetime):
        return scan_binary_markets(ds.binary_markets, books, fee_model=fees, now=ts) + detect_logical_arbs(
            ds.logical_rules, ds.markets_by_id, books, fee_model=fees, now=ts
        )

    engine = ReplayEngine(account=account, scanner=_scan, cooldown_seconds=5.0)
    report = engine.replay_file(DEFAULT_REPLAY_PATH, settle_at_end=True)

    assert report.trades_executed >= 4
    assert report.total_realized_pnl_usd > 0
    assert report.ending_equity_usd > 1000.0
    assert report.locked_capital_usd == pytest.approx(0.0)


def test_cli_offline_commands_smoke() -> None:
    runner = CliRunner()
    for args in [
        ["demo"],
        ["demo", "--fee-mode", "polymarket_quadratic"],
        ["book", "--token-id", "tok_fomc_yes", "--buy-shares", "80"],
        ["replay"],
        ["replay", "--leg-risk", "--miss-prob", "0.25"],
        ["kelly", "--prob", "0.65", "--price", "0.55", "--bankroll", "1000"],
        ["mm-sim", "--steps", "100"],
    ]:
        result = runner.invoke(app, args)
        assert result.exit_code == 0, f"CLI 失败 ({args}): {result.output}"
