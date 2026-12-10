# learn-polymarket · 从零开始的 Polymarket 预测市场套利实验室

面向**会写代码、懂基础概率论，但金融与 Polymarket 零基础**学习者的渐进式实战课程与纸面模拟交易工程。

> **安全边界**：本仓库全程只调用 Polymarket **公开只读行情 API**（无需钱包、无需私钥、零真金白银风险），并内置完整离线教学样本，**断网也能一键跑通所有实验与回放**。

---

## 快速上手（3 分钟体验）

前置环境：Python 3.12+ 与 `uv`。

```bash
# 1. 同步依赖
uv sync

# 2. 零网络一键演示（单市场套利、NegRisk、跨市场逻辑套利 + L2 滑点 + 单腿风险蒙特卡洛）
uv run polyarb demo

# 3. 直观体验“卖一价幻觉” vs 真实 L2 盘口吃单滑点（VWAP）
uv run polyarb book --token-id tok_fomc_yes --buy-shares 80

# 4. 在纸面模拟盘中回放内置盘口流（对比关闭/开启单腿风险）
uv run polyarb replay
uv run polyarb replay --leg-risk --miss-prob 0.25

# 5. 运行主工程全部测试
uv run pytest tests/
```

如果你想连接真实 Polymarket 公开盘口（只读，不下单）：

```bash
# 实时 REST 扫描（如遇地区网络限制可加 --proxy http://127.0.0.1:7890）
uv run polyarb scan --mode rest --limit 15

# WebSocket 实时增量盘口扫描（20 秒）
uv run polyarb scan --mode ws --limit 10 --duration 20

# 录制一段真实 WebSocket 行情，再用 replay 离线复盘
uv run polyarb record --duration 30 --output data/recordings/live.jsonl
```

---

## 渐进式学习路线（建议按顺序学）

每章均按 **「大白话类比 → 中英术语 → 手算例子 → 运行 CLI 验证 → 动手写代码通关 → 新手踩坑点」** 编排：

| 章节 | 主题 | 对应核心代码 | 配套练手关卡 |
| :--- | :--- | :--- | :--- |
| [第 00 课](docs/lessons/00_finance_and_market_basics.md) | **零基础前置**：从买菜挂单看懂订单簿、买卖价差、滑点、套利与年化 | `models.py`, `engine/fees.py` | — |
| [第 01 课](docs/lessons/01_polymarket_mechanics.md) | **Polymarket 核心机制**：二元合约、USDC、CTF Split/Merge 与互补订单簿 | `models.py` | [ex01_orderbook_vwap.py](exercises/ex01_orderbook_vwap.py) |
| [第 02 课](docs/lessons/02_orderbook_l2_and_feeds.md) | **订单簿微结构与行情流**：L2 深度 VWAP、费率/APY、REST + WebSocket 盘口维护 | `engine/matcher.py`, `clients/` | [ex01_orderbook_vwap.py](exercises/ex01_orderbook_vwap.py), [ex07_orderbook_delta.py](exercises/ex07_orderbook_delta.py) |
| [第 03 课](docs/lessons/03_binary_arbitrage.md) | **单市场无风险套利**：买齐 `YES+NO < $1` vs 铸造拆卖 `> $1` 与最优份数求解 | `strategies/binary.py` | [ex02_binary_arb.py](exercises/ex02_binary_arb.py) |
| [第 04 课](docs/lessons/04_negrisk_arbitrage.md) | **多选一互斥套利（NegRisk）**：`sum(YES) < $1`、全买 NO、木桶效应与非穷尽陷阱 | `strategies/negrisk.py` | [ex03_negrisk_arb.py](exercises/ex03_negrisk_arb.py) |
| [第 05 课](docs/lessons/05_logical_combinatorial_arb.md) | **跨市场逻辑套利**：阶梯单调性、蕴含/互斥超级复制组合与 UMA 预言机风险 | `strategies/logical.py` | [ex04_logical_arb.py](exercises/ex04_logical_arb.py) |
| [第 06 课](docs/lessons/06_execution_kelly_mm.md) | **执行风险与量化进阶**：单腿风险（Leg Risk）、纸面回放、凯利公式与做市逆向选择 | `engine/leg_risk.py`, `engine/paper.py`, `strategies/quant_intro.py` | [ex05_leg_risk_ev.py](exercises/ex05_leg_risk_ev.py), [ex06_kelly_sizing.py](exercises/ex06_kelly_sizing.py) |

随时查阅：[中英双语核心术语表（Glossary）](docs/glossary.md) | [Python 语法导读（Python Primer）](docs/python_primer.md) | [进阶开源项目参考（Further Reading）](docs/further_reading.md)。

---

## 动手练手关卡（`exercises/`）

主代码 `src/polyarb/` 开箱即可运行；每学完一章，打开 `exercises/` 里对应的 `TODO` 骨架亲手实现核心算法，再用自动判题测试验收：

```bash
# 运行全部练手关卡判题（初始状态会提示 NotImplementedError，完成后逐个变绿）
uv run pytest exercises/

# 只验证某一关，例如第 1 关：
uv run pytest exercises/test_exercises.py -k ex01
```

详见 [exercises/README.md](exercises/README.md)。

---

## 仓库目录结构

```text
learn-polymarket/
├── docs/
│   ├── glossary.md              # 分层中英双语金融 + Polymarket + 量化术语表
│   ├── python_primer.md         # 阅读本项目与大型量化工程必备 Python 语法导读
│   ├── further_reading.md       # 进阶开源项目参考与学习衔接路线
│   └── lessons/                 # 00 ~ 06 零基础渐进式讲义
├── data/
│   ├── fixtures/                # 内置离线市场盘口与回放流（零网络可跑）
│   └── rules/                   # 声明式跨市场逻辑约束 YAML 示例
├── src/polyarb/
│   ├── models.py                # 领域模型（OrderBook, BinaryMarket, NegRiskEvent 等）
│   ├── fixtures.py              # 离线教学数据集加载器
│   ├── cli.py                   # Rich 终端命令行实验室
│   ├── clients/                 # Gamma REST, CLOB REST, CLOB WebSocket 与录制器
│   ├── engine/                  # L2 VWAP 撮合器、费率/APY、Leg Risk 与纸面回放引擎
│   └── strategies/              # Binary, NegRisk, Logical 套利与 Kelly/MM 教学模块
├── exercises/                   # 7 个核心算法与状态机 TODO 练手题 + pytest 自动判题
└── tests/                       # 主工程单元测试与端到端回放集成测试
```
