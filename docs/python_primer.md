# 阅读本项目与大型量化工程必备 Python 语法导读（Python Primer）

> **适合谁读**：如果你会写基础 Python（变量、函数、`list`/`dict`、`for` 循环），但在翻看 `src/polyarb/` 时遇到 `BaseModel`、`Field`、`@field_validator`、`@dataclass`、`@property`、`async/await`、`httpx`、`websockets` 觉得有点陌生——花 10 分钟通读本页即可扫清全部阅读障碍。

现代量化交易与预测市场机器人工程中，**最常出现的 6 个 Python 语法积木**在本仓库全部有最小、最直观的真实用法。下面逐一用本仓库源码对照拆解。

---

## 1. Pydantic：`BaseModel`、`Field` 与 `@field_validator`

- **一句话大白话**：带**自动安检门**的数据结构。数据进门时自动做类型转换、范围检查和格式清洗，不合格直接报错拦截。
- **为什么量化项目必须用**：交易所 API 返回的 JSON 经常藏着脏数据（价格是字符串 `"0.45"` 而不是浮点数 `0.45`、份数为 `0`、档位没按价格排序）。如果在策略算钱时才踩坑，轻则算错收益，重则发错单。

### 本仓真实代码（[src/polyarb/models.py](../src/polyarb/models.py)）

```python
from pydantic import BaseModel, Field, field_validator


class PriceLevel(BaseModel):
    # Field(..., ge=0.0, le=1.0) 表示必填字段，且必须满足 0.0 <= price <= 1.0
    price: float = Field(..., ge=0.0, le=1.0, description="单份价格（USDC，范围 0~1）")
    size: float = Field(..., gt=0.0, description="该价位可成交份数（Shares）")


class OrderBook(BaseModel):
    token_id: str
    # default_factory=list 确保每个订单簿拿到自己独立的新列表，避免多个对象共用同一个 []
    bids: list[PriceLevel] = Field(default_factory=list)
    asks: list[PriceLevel] = Field(default_factory=list)

    # @field_validator 会在创建 OrderBook 时自动触发，强制把买盘按价格从高到低排好
    @field_validator("bids")
    @classmethod
    def _sort_bids_desc(cls, levels: list[PriceLevel]) -> list[PriceLevel]:
        return sorted(levels, key=lambda lv: lv.price, reverse=True)
```

- **看懂要点**：
  1. `Field(..., ge=0.0, le=1.0)` 里的 `...` 表示“必填”，`ge` = 大于等于，`le` = 小于等于，`gt` = 严格大于。
  2. `default_factory=list` 避免 Python 经典坑“可变默认参数（所有实例共享同一个列表）”。
  3. `@field_validator("bids")` 只在**初始化对象**时自动运行；如果后续直接 `book.bids = ...` 赋值（如 `apply_delta` 增量更新），需要手动保持有序。

---

## 2. `@dataclass(frozen=True)`：轻量只读结果容器

- **一句话大白话**：少写一堆 `__init__` 模板代码的轻量结构体；加上 `frozen=True` 后变成**只读不可改**，防止后续代码手误篡改结算结果。
- **为什么既用 Pydantic 又用 `dataclass`**：
  - **外部边界**（解析交易所 JSON、读取 YAML 规则）：用 `Pydantic BaseModel`，享受严格安检与自动类型转换。
  - **内部计算结果**（撮合回执、凯利仓位、仿真报告）：数据已在内存里验证过，用标准库 `@dataclass(frozen=True)` 零额外开销、速度更快。

### 本仓真实代码（[src/polyarb/engine/matcher.py](../src/polyarb/engine/matcher.py)）

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class FillResult:
    token_id: str
    side: Side
    requested_shares: float
    filled_shares: float
    total_notional_usd: float
    vwap: float
```

- **看懂要点**：Python 会自动根据字段生成 `__init__`、`__repr__`（打印可读）和 `__eq__`（比较相等）；因为 `frozen=True`，任何试图写 `fill.vwap = 0.5` 的代码都会立刻抛出异常，保证账本和回执数据不被意外污染。

---

## 3. `@property`：把计算函数伪装成只读属性

- **一句话大白话**：写起来像函数，用起来像普通字段（`book.best_bid`，不用加括号 `()`）。
- **为什么量化项目常用**：买一价、中间价、买卖价差都是**随时随地从最新盘口派生的指标**。如果把 `spread` 存成普通变量，盘口一变就容易忘记同步导致“陈旧数据”；用 `@property` 每次读取时实时现算，永远与当前 `bids`/`asks` 一致。

### 本仓真实代码（[src/polyarb/models.py](../src/polyarb/models.py)）

```python
class OrderBook(BaseModel):
    ...

    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid
```

- **看懂要点**：看到 `book.spread` 或 `fill.is_complete` 时，别误以为它是写死的静态字段——去类定义里搜 `def spread` 就能看到它的实时计算公式。

---

## 4. `async` / `await` 与 `asyncio.run(...)`：异步协程

- **一句话大白话**：等网络回包的时候**别干坐着发呆**，先把 CPU 交出去干别的活（比如同时收 WebSocket 推送、发心跳包、刷新终端界面），回包到了再接回来继续算。
- **为什么量化项目离不开**：一个机器人往往同时订阅几十个市场的行情、定时发 `PING` 保活、还要刷新日志。如果用同步阻塞写法，一个请求卡 200 毫秒，整个程序就冻住 200 毫秒。

### 本仓真实代码（[src/polyarb/cli.py](../src/polyarb/cli.py)）

```python
import asyncio


# 1. 定义异步函数（协程）必须加 async def
async def _run() -> None:
    # 2. 遇到耗时网络 IO 时用 await 挂起等待，期间事件循环可调度其他任务
    markets = await gamma.fetch_active_markets(limit=limit)
    books = await clob.fetch_orderbooks_batch(token_ids)


# 3. 同步入口（如 CLI 命令函数）通过 asyncio.run(...) 启动整个异步事件循环
asyncio.run(_run())
```

- **新手常见误区**：
  - 调用 `async def` 函数时忘了写 `await`，拿到的是一个 `<coroutine object>` 而不是结果，函数体根本没执行。
  - 只有**网络/文件等待**适合 `async/await`；纯 CPU 数学计算（如 L2 逐档吃单、凯利公式）保持普通同步函数 `def` 即可，更简单也更容易写单元测试。

---

## 5. `httpx.AsyncClient`：异步 REST 客户端与 `async with`

- **一句话大白话**：异步版的 `requests`，用来向 Polymarket 的 Gamma / CLOB HTTP 接口拉取市场列表与盘口快照。
- **为什么用 `async with`**：`async with` 是异步上下文管理器，进入时建立 HTTP 连接池，离开代码块时（哪怕中途报错）也会自动安全关闭连接，避免“连接泄漏”。

### 本仓真实代码（[src/polyarb/clients/clob_rest.py](../src/polyarb/clients/clob_rest.py)）

```python
import httpx


async def fetch_orderbooks_batch(self, token_ids: list[str], chunk_size: int = 50) -> dict[str, OrderBook]:
    async with self._make_client() as client:
        for start in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[start : start + chunk_size]
            resp = await client.post("/books", json=[{"token_id": tid} for tid in chunk])
            resp.raise_for_status()  # 若 HTTP 状态码为 4xx/5xx，立刻抛异常而不是悄悄解析错误 JSON
            items = resp.json()
```

- **看懂要点**：在同一个 `async with` 里循环发多个请求会**复用底层 TCP/TLS 连接**，比每次新建连接快得多；`resp.raise_for_status()` 是工程好习惯，防止把报错页面当盘口数据解析。

---

## 6. `websockets`：长连接实时流与增量状态机

- **一句话大白话**：REST 像“每隔几秒打一次电话问最新价格”，WebSocket 像“一直保持通话，对方一有价格变动立刻报给你”。
- **工程核心套路**：先用 REST 拉一次全量快照打底，再连上 WebSocket，用 `async for` 持续收消息——收到全量快照就覆盖，收到增量（Delta）就局部修改内存订单簿，同时定期发 `PING` 防止连接被服务器掐断。

### 本仓真实代码（[src/polyarb/clients/clob_ws.py](../src/polyarb/clients/clob_ws.py)）

```python
import websockets


async with websockets.connect(self.ws_url, ping_interval=None) as ws:
    # 1. 连上后先发订阅消息，告诉交易所我要监听哪些 token_id
    await ws.send(json.dumps({"assets_ids": token_ids, "type": "market"}))

    # 2. 持续等待下一条推送（带超时，避免一直卡死无法退出）
    raw_msg = await asyncio.wait_for(ws.recv(), timeout=timeout)

    # 3. 交给本地状态机增量更新内存中的 L2 订单簿
    changed_tokens = store.apply_ws_message(raw_msg)
```

- **实战练手**：想真正吃透“收到 WebSocket 增量消息后怎么改本地订单簿、遇到 `size=0` 怎么删档”，可以直接去做第 07 关练手题 [exercises/ex07_orderbook_delta.py](../exercises/ex07_orderbook_delta.py)！

---

## 7. 速查表：这 6 个积木如何衔接到大型开源项目？

当你学完本仓库、准备去读 [进阶开源项目参考（Further Reading）](further_reading.md) 中的大型工程时，会发现它们只是把这 6 个积木按更严格的性能和规模放大了：

| 本仓库积木 | 在本仓库里的位置 | 在大型开源项目里的对应形态 |
| :--- | :--- | :--- |
| `Pydantic BaseModel` | `models.py`、`strategies/logical.py` | `polymarket-agents` 的市场/事件模型、配置 Schema 校验 |
| `@dataclass(frozen=True)` | `engine/matcher.py`、`strategies/quant_intro.py` | 内部事件对象、订单回执、仿真指标（或升级为 Cython / Rust Struct） |
| `@property` | `OrderBook.best_bid` / `spread` | 盘口衍生指标（微价格、盘口不平衡度、持仓市值） |
| `async` / `await` | `clients/`、`cli.py` | `hummingbot` 多交易所并发协程调度、`asyncio.TaskGroup` |
| `httpx.AsyncClient` | `clients/gamma.py`、`clients/clob_rest.py` | 带限流重试（Retry / Rate Limiter）与签名鉴权的 REST 执行网关 |
| `websockets` + 状态机 | `clients/clob_ws.py`（`LocalOrderBookStore`） | 断线重连、序列号校验（Sequence Gap Check）、多源行情聚合引擎 |
