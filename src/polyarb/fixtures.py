"""内置离线教学样本加载器（确保零网络即可运行所有课程实验与回放）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from polyarb.models import BinaryMarket, NegRiskEvent, OrderBook
from polyarb.strategies.logical import LogicalRuleSet, load_logical_rules

# 默认数据目录位于项目根路径的 data/
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE_PATH = PROJECT_ROOT / "data" / "fixtures" / "sample_markets.json"
DEFAULT_RULES_PATH = PROJECT_ROOT / "data" / "rules" / "sample_rules.yaml"
DEFAULT_REPLAY_PATH = PROJECT_ROOT / "data" / "fixtures" / "sample_replay.jsonl"


@dataclass
class OfflineDataset:
    """完整的离线教学数据集。"""

    timestamp: datetime
    binary_markets: list[BinaryMarket]
    negrisk_events: list[NegRiskEvent]
    books: dict[str, OrderBook]
    logical_rules: LogicalRuleSet

    @property
    def markets_by_id(self) -> dict[str, BinaryMarket]:
        mapping = {m.market_id: m for m in self.binary_markets}
        for ev in self.negrisk_events:
            for m in ev.markets:
                mapping[m.market_id] = m
        return mapping


def load_offline_dataset(
    fixture_path: Path | None = None,
    rules_path: Path | None = None,
) -> OfflineDataset:
    """加载内置 JSON 盘口样本与 YAML 逻辑约束规则。"""
    fpath = fixture_path or DEFAULT_FIXTURE_PATH
    rpath = rules_path or DEFAULT_RULES_PATH
    raw = json.loads(fpath.read_text(encoding="utf-8"))

    ts_raw = raw.get("generated_at")
    ts = (
        datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if isinstance(ts_raw, str)
        else datetime.now(timezone.utc)
    )

    binary_markets = [BinaryMarket.model_validate(item) for item in raw.get("binary_markets", [])]
    negrisk_events = [NegRiskEvent.model_validate(item) for item in raw.get("negrisk_events", [])]
    books: dict[str, OrderBook] = {}
    for tid, b_raw in raw.get("orderbooks", {}).items():
        books[tid] = OrderBook.from_raw_levels(
            token_id=tid,
            raw_bids=b_raw.get("bids", []),
            raw_asks=b_raw.get("asks", []),
            timestamp=ts,
        )

    logical_rules = load_logical_rules(rpath) if rpath.exists() else LogicalRuleSet()
    return OfflineDataset(
        timestamp=ts,
        binary_markets=binary_markets,
        negrisk_events=negrisk_events,
        books=books,
        logical_rules=logical_rules,
    )
