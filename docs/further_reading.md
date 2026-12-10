# 进阶开源项目参考（Further Reading & Next Steps）

当你学完本仓库的 `00 ~ 06` 课与 `exercises/` 练手关卡后，已经掌握了订单簿（Order Book）、成交量加权均价（VWAP）、条件代币框架（CTF）、多选一互斥（NegRisk）、逻辑超级复制套利、单腿成交风险（Leg Risk）、凯利公式（Kelly Criterion）与做市逆向选择（Adverse Selection）的核心直觉。

本文档整理了社区与开源生态中体量更大、更偏向生产或科研深水区的代表性开源项目，方便你按兴趣方向平滑进阶。

> **检索与阅读提示**：以下按 `GitHub 仓库标识（owner/repo）` 分类整理；不同开源项目更新频繁，实盘接入或资金操作前请务必自行核对对应仓库的 README、依赖版本与安全边界。

---

## 一、Polymarket 生态实战框架与 AI Agent

这一类项目默认你已经看懂 Gamma / CLOB 盘口机制，直接提供实盘签名、自动化扫描或大模型决策脚手架。

| 仓库 / 项目 | 核心定位 | 你在其中会用到本仓库的哪些前置概念 |
| :--- | :--- | :--- |
| `Polymarket/py-clob-client-v2` | Polymarket 官方 Python CLOB 客户端（原 V1 `py-clob-client` 已归档） | 二元合约 `token_id`、L2 盘口买卖方向、限价单/吃单与 Polygon 链上签名域 |
| `Polymarket/agents` & `Polymarket/agent-skills` | 官方开源的 AI 交易 Agent 框架与技能工具集 | Gamma 元数据查询、CLOB 盘口读取、结合新闻检索（RAG）与仓位控制下单 |
| `kmizzi/karb` | 专注 Polymarket 纯套利的异步 Python Bot（含 WebSocket 与监控看板） | `YES + NO < $1` 束套利、WebSocket 增量流订阅与低延迟异步执行 |
| `ImMike/polymarket-arbitrage` | 跨平台（Polymarket vs Kalshi）与单市场结构性套利扫描框架 | 隐含概率偏差、二元完备集定价与最小下单门槛/滑点控制 |
| `CarlosIbCu/polymarket-kalshi-btc-arbitrage-bot` | 跨所 BTC 合约套利全栈模板（FastAPI 后端 + Next.js 看板） | 跨市场价差监控、工程化分层与纸面/干跑（Dry-Run）模式 |
| `Follow-SM/polymarket-arbitrage-starter-kit` | 结合 Binance 现货微结构信号驱动 Polymarket 报价的做市/套利模板 | 外部价格跳变信号、逆向选择（Toxic Flow）防御与异步撤单 |
| `artvandelay/polymarket-agents` / `BlockRunAI/polymarket-agent` | 社区 MCP 服务与多模型共识交易 Agent 框架 | 赔率读取、盘口价差（Spread）诊断与凯利公式仓位管理 |

---

### 本阶段可重点补齐的实战课题
1. **EIP-712 订单签名与 Polygon USDC.e 授权**：从本仓库“只读 + 纸面盘”过渡到真实签名流程（参见 `py-clob-client-v2`）。
2. **链上 CTF `Split` / `Merge` 与 NegRisk `Convert`**：把资金从长期锁仓解放出来的真实智能合约交互。
3. **跨平台口径对齐（Oracle / Settlement Alignment）**：例如比较 Polymarket 与 Kalshi 时，如何规避第 05 课讲的“数据源或时间差 1 小时”导致的结算黑天鹅。

---

## 二、微结构、高频做市与精细回测引擎

本仓库的 `PaperAccount` 与 `ReplayEngine` 为了方便零基础理解，省略了“挂单排队位置（Queue Position）”与“毫秒级网络延迟”；如果你想深入专业做市与高频交易，建议直接研读下面这些项目：

| 仓库 / 项目 | 规模 / 定位 | 解决什么更深层的问题 |
| :--- | :--- | :--- |
| `nkaz001/hftbacktest` | 约 `5.2k+` Stars，Python + Rust 编写的高频做市回测与实盘框架 | 完整模拟 **L2/L3 逐笔盘口、限价单排队位置（Queue Position）以及行情/发单网络延迟**，附带 Binance/Bybit 做市示例 |
| `hummingbot/hummingbot`（配合社区 `Quants Lab`） | 约 `21.7k+` Stars，工业级加密做市与套利框架 | 学习多交易所 WebSocket 状态机、库存风险控制（Inventory Risk）与模块化生产策略架构 |
| `Aggeloschrys/options-mm-simulator` | 期权与做市仿真教学项目 | 用蒙特卡洛引擎演示 **Avellaneda-Stoikov** 最优报价模型（根据当前库存动态偏移买卖报价）与 Greeks 对冲 |

---

## 三、泛量化金融大型开源课程（TradFi & Crypto ML）

如果你的目标不局限于预测市场结构性套利，而是系统学习传统量化、统计套利与机器学习因子研究，以下大型开源项目体量更大、偏重科研与策略广度：

| 仓库 / 项目 | 规模 / 定位 | 核心覆盖内容 |
| :--- | :--- | :--- |
| `stefan-jansen/machine-learning-for-trading` | 约 `22.3k+` Stars，经典《Machine Learning for Trading》配套工程 | 金融数据清洗、特征工程、防过拟合回测（如 Deflated Sharpe Ratio）、梯度提升、深度时序模型与强化学习对冲 |
| `MeridianAlgo/Learn-Quant` | Python 量化入门开源项目（偏 Notebook 教学） | 配对交易（Pairs Trading）、动量策略、均值回归与基础做市注释示例 |
| `je-suis-tm/quant-trading` | 热门 Python 策略脚本集合 | 常见技术指标策略、蒙特卡洛仿真、配对交易与形态识别 |
| `QuantInsti`（`Quantra` 免费课程仓库） | 教学机构开源 Notebook 与练习集 | Python 交易基础、金融机器学习入门、期权期货策略与券商接口对接 |
| `wilsonfreitas/awesome-quant` | 社区整理的量化开源工具索引大全 | 按数值计算、定价、回测、组合优化与另类数据分类的 Python 生态库导航 |

---

## 四、推荐学习衔接路线

```text
[1. 本仓库 learn-polymarket]
    零基础建直觉：第 00~06 课 + exercises/ex01~ex06
    搞懂：L2 VWAP、木桶效应、CTF、NegRisk、逻辑套利、Leg Risk、Kelly、逆向选择
            ↓
[2. 深入微结构与回测]
    nkaz001/hftbacktest  —— 理解限价单排队位置、真实延迟与 Maker 成交率
    hummingbot + Quants Lab —— 理解生产级策略生命周期与库存控制
            ↓
[3. 深入 Polymarket 实盘与 AI 自动化]
    Polymarket/py-clob-client-v2 —— 理解订单签名与执行
    Polymarket/agents 或 kmizzi/karb —— 结合自身策略做小额受控实验
```
