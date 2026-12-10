# 内置离线教学样本加载器（确保零网络即可运行所有课程实验与回放）

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from polyarb.models import BinaryMarket, NegRiskEvent, OrderBook
from polyarb.strategies.logical import LogicalRuleSet, load_logical_rules

# 默认数据目录位于项目根路径的 data/；parents[2] 表示从当前文件向上跳两级目录（engine/polyarb -> src -> 项目根目录）
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE_PATH = PROJECT_ROOT / "data" / "fixtures" / "sample_markets.json"
DEFAULT_RULES_PATH = PROJECT_ROOT / "data" / "rules" / "sample_rules.yaml"
DEFAULT_REPLAY_PATH = PROJECT_ROOT / "data" / "fixtures" / "sample_replay.jsonl"


# 完整的离线教学数据集；@dataclass 自动生成 __init__ 等样板代码
@dataclass
class OfflineDataset:
    timestamp: datetime
    binary_markets: list[BinaryMarket]
    negrisk_events: list[NegRiskEvent]
    books: dict[str, OrderBook]
    logical_rules: LogicalRuleSet

    # 把独立二元市场和 NegRisk 多选一子市场汇总成“market_id -> 市场对象”字典，方便按 ID 快速查找
    @property
    def markets_by_id(self) -> dict[str, BinaryMarket]:
        mapping = {m.market_id: m for m in self.binary_markets}
        for ev in self.negrisk_events:
            for m in ev.markets:
                mapping[m.market_id] = m
        return mapping


# 加载内置 JSON 盘口样本与 YAML 逻辑约束规则（未传自定义路径时回退使用默认样本）
def load_offline_dataset(
    fixture_path: Path | None = None,
    rules_path: Path | None = None,
) -> OfflineDataset:
    fpath = fixture_path or DEFAULT_FIXTURE_PATH
    rpath = rules_path or DEFAULT_RULES_PATH
    raw = json.loads(fpath.read_text(encoding="utf-8"))

    # 解析时间戳：把 ISO 末尾的 "Z" 替换为 "+00:00" 统一解析成 UTC 时间
    ts_raw = raw.get("generated_at")
    ts = (
        datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if isinstance(ts_raw, str)
        else datetime.now(timezone.utc)
    )

    # model_validate 会把原始 JSON 字典校验并转换成强类型的 Pydantic 模型对象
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

    # 逻辑规则 YAML 是可选的；如果文件不存在就返回空规则集，不报错中断
    logical_rules = load_logical_rules(rpath) if rpath.exists() else LogicalRuleSet()
    return OfflineDataset(
        timestamp=ts,
        binary_markets=binary_markets,
        negrisk_events=negrisk_events,
        books=books,
        logical_rules=logical_rules,
    )
