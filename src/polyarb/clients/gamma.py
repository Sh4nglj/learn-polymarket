"""
Gamma API 只读客户端：用于发现 Polymarket 上的活跃事件与二元/NegRisk 市场元数据。

Polymarket API 分工（新手必懂）：
- Gamma API（gamma-api.polymarket.com）：提供“商品目录”——市场问题文本、截止日期、
  YES/NO 对应的 token_id、是否属于 NegRisk 多选一事件等元数据。
- CLOB API（clob.polymarket.com）：提供“实时报价与盘口”——拿着 token_id 去查 L2 订单簿。

全程只读公开接口，无需登录、无需钱包、无需 API Key。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import httpx

from polyarb.models import BinaryMarket, NegRiskEvent

GAMMA_BASE_URL = "https://gamma-api.polymarket.com"


# Gamma API 经常把列表字段编码成 JSON 字符串（如 '["Yes","No"]'），这里做兼容解析
def _parse_json_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except json.JSONDecodeError:
            return []
    return []


# 将 ISO 格式时间字符串转为带时区的 datetime；把末尾 "Z" 替换为 "+00:00" 便于统一解析，异常时返回 None
def _parse_iso_dt(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


# 将 Gamma 返回的单条市场字典解析为 BinaryMarket；若缺少成对 token_id 则返回 None
def parse_binary_market(
    raw: dict[str, Any],
    event_id: str | None = None,
    event_title: str | None = None,
) -> BinaryMarket | None:
    token_ids = _parse_json_list(raw.get("clobTokenIds"))
    outcomes = _parse_json_list(raw.get("outcomes"))
    if len(token_ids) < 2:
        return None

    # 尝试按 "Yes"/"No" 匹配索引；若标签不是标准 Yes/No 则默认第 0 个为 YES、第 1 个为 NO
    yes_idx, no_idx = 0, 1
    lowered = [o.strip().lower() for o in outcomes]
    if "yes" in lowered and "no" in lowered:
        yes_idx = lowered.index("yes")
        no_idx = lowered.index("no")

    return BinaryMarket(
        market_id=str(raw.get("id") or raw.get("conditionId") or ""),
        question=str(raw.get("question") or ""),
        yes_token_id=token_ids[yes_idx],
        no_token_id=token_ids[no_idx],
        slug=str(raw.get("slug") or ""),
        end_date=_parse_iso_dt(raw.get("endDate") or raw.get("endDateIso")),
        neg_risk=bool(raw.get("negRisk", False)),
        active=bool(raw.get("active", True)) and not bool(raw.get("closed", False)),
        event_id=event_id,
        event_title=event_title,
        outcome_name=str(raw.get("groupItemTitle") or raw.get("question") or ""),
    )


# Gamma 公开元数据只读客户端（支持 HTTP 代理与超时配置）
class GammaClient:
    def __init__(
        self,
        base_url: str = GAMMA_BASE_URL,
        timeout: float = 15.0,
        proxy: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.proxy = proxy

    # 构造异步 HTTP 客户端（需配合 async with 使用，确保请求结束后自动关闭连接）
    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            proxy=self.proxy,
            headers={"User-Agent": "learn-polymarket/0.1 (educational-readonly)"},
        )

    # 拉取活跃且开启订单簿的二元市场列表（按成交量降序，便于观察高流动性盘口）
    async def fetch_active_markets(self, limit: int = 30) -> list[BinaryMarket]:
        params = {
            "active": "true",
            "closed": "false",
            "limit": str(limit),
            "order": "volumeNum",
            "ascending": "false",
        }
        # async with + await 异步等待响应；raise_for_status() 会在 HTTP 非 2xx 时抛出异常
        async with self._make_client() as client:
            resp = await client.get("/markets", params=params)
            resp.raise_for_status()
            payload = resp.json()

        markets: list[BinaryMarket] = []
        for item in payload:
            # 未开启 CLOB 订单簿的市场无法查盘口，直接跳过
            if item.get("enableOrderBook") is False:
                continue
            mkt = parse_binary_market(item)
            if mkt and mkt.active:
                markets.append(mkt)
        return markets

    # 拉取活跃的 NegRisk 多选一互斥事件及其下属子市场
    async def fetch_negrisk_events(self, limit: int = 20) -> list[NegRiskEvent]:
        params = {
            "active": "true",
            "closed": "false",
            "limit": str(limit),
            "order": "volume",
            "ascending": "false",
        }
        async with self._make_client() as client:
            resp = await client.get("/events", params=params)
            resp.raise_for_status()
            payload = resp.json()

        events: list[NegRiskEvent] = []
        for ev in payload:
            raw_markets = ev.get("markets") or []
            # 只保留标记为 negRisk 且至少包含 2 个子选项的事件
            if not ev.get("negRisk") or len(raw_markets) < 2:
                continue
            ev_id = str(ev.get("id") or "")
            ev_title = str(ev.get("title") or "")
            # :=（海象运算符）在列表推导式里边解析边赋值给 m，过滤出开启盘口且仍活跃的子市场
            parsed_mkts = [
                m
                for raw_m in raw_markets
                if raw_m.get("enableOrderBook") is not False
                and (m := parse_binary_market(raw_m, event_id=ev_id, event_title=ev_title)) is not None
                and m.active
            ]
            if len(parsed_mkts) < 2:
                continue
            # 启发式判断：若存在 Other 兜底或未开启“允许补充新选项”，实盘仍需人工核对规则
            has_other = any("other" in (m.outcome_name or "").lower() for m in parsed_mkts)
            is_exhaustive = has_other or not bool(ev.get("negRiskAugmented", False))
            events.append(
                NegRiskEvent(
                    event_id=ev_id,
                    title=ev_title,
                    slug=str(ev.get("slug") or ""),
                    markets=parsed_mkts,
                    is_exhaustive=is_exhaustive,
                    end_date=_parse_iso_dt(ev.get("endDate")),
                )
            )
        return events
