# 第 02 课 · 订单簿微结构、费率模型与 REST + WebSocket 行情流

> **本课目标**：掌握量化系统最核心的两项底层工程能力：
> 1. 精确计算 L2 订单簿吃单成本（VWAP 滑点 + 动态费率 + Gas + 年化）；
> 2. 理解如何用 **REST 快照 + WebSocket 增量推送** 在本地内存维护实时 L2 订单簿。

---

## 1. 为什么“卖一价套利”大多是海市蜃楼？

假设你看到这样一个市场：
- `YES` 卖盘：`[$0.45 × 40 份, $0.48 × 60 份, $0.54 × 100 份]`
- `NO` 卖盘：`[$0.50 × 50 份, $0.51 × 50 份, $0.55 × 100 份]`

如果你只看卖一价：`0.45 + 0.50 = $0.95`，心想“太棒了，冲 200 份稳赚 `$10`！”。
让我们手算一下买 200 份的惨剧：
- 前 40 份：`YES@$0.45 + NO@$0.50 = $0.95` → 赚 `40 × $0.05 = +$2.00`
- 第 41~50 份（10 份）：`YES@$0.48 + NO@$0.50 = $0.98` → 赚 `10 × $0.02 = +$0.20`
- 第 51~100 份（50 份）：`YES@$0.48 + NO@$0.51 = $0.99` → 赚 `50 × $0.01 = +$0.50`
- **第 101~200 份（100 份）**：`YES@$0.54 + NO@$0.55 = $1.09` → **倒亏 `100 × $0.09 = -$9.00`！**

合计：`+$2.70 - $9.00 = -$6.30`！你本来能稳赚 `$2.70`，结果贪心买成 200 份直接亏了 `$6.30`！

### 核心算法：多盘口同步逐档推进（Multi-Book Level Sweep）
怎样精准算出净利润最大的最优份数 $Q^*$（上例中正好是 `100` 份）？
思路非常符合程序员直觉——**双指针/多指针贪心推进**：
1. 给每条腿放一个指针 `idx[i] = 0`，记录当前档位剩余份数 `rem[i]`。
2. 计算“再多买 1 份组合”的**边际成本** = `sum(当前档位价格 + 该价格对应的单份手续费)`。
3. 只要 `边际成本 < 保底回款 ($1.00)`，说明继续买还能增加总利润：
   - 同步吃下所有腿中的最小剩余量 `step = min(rem)`（木桶效应！）。
   - 扣减每条腿的 `rem[i]`，哪条腿归零就把它的指针往下一档推进。
4. 一旦 `边际成本 >= $1.00`，立刻 `break` 停手！

你可以直接阅读 [src/polyarb/engine/matcher.py](../../src/polyarb/engine/matcher.py) 里的 `max_profitable_shares_for_buy_bundle`，总共不到 50 行代码，是全仓库最重要的算法之一。

---

## 2. 费率模型（Fee Model）与动态费率直觉

Polymarket 不同类别的市场费率不同，本项目在 [src/polyarb/engine/fees.py](../../src/polyarb/engine/fees.py) 提供了三种可切换模式：
1. `zero`：零交易手续费（Polymarket 许多标准事件市场，仅需考虑链上 Split/Merge 的 Polygon Gas，约 `$0.01~$0.03`）。
2. `flat_bps`：按成交金额收固定比例，例如 `15 bps = 0.15%`。
3. `polymarket_quadratic`（预测市场特色动态费率）：
   $$\text{fee}(p) = r \cdot p \cdot (1 - p)$$
   - 为什么这样设计？看这个抛物线：当 `p = 0.50`（悬念最大）时，`p(1-p) = 0.25` 费率最高；当 `p = 0.99`（尘埃落定）时，`p(1-p) = 0.0099` 费率极低！这样既能防高频套利滥用，又不会把 99 分的高胜率盘口费率抽干。

立刻对比一下加了动态费率后的套利变化：

```bash
uv run polyarb demo --fee-mode zero
uv run polyarb demo --fee-mode polymarket_quadratic
```

观察你会发现：**零费率下赚钱的机会，加上动态费率后利润会大幅缩水，甚至直接消失！**

---

## 3. 行情架构：REST 快照 + WebSocket 增量状态机

> 阅读 `src/polyarb/clients/` 里的异步网络代码时，如对 `async/await`、`httpx.AsyncClient`、`websockets` 不熟悉，可随时对照 [Python 语法导读（Python Primer）](../python_primer.md)。

Polymarket 提供两套公开只读接口（实现位于 `src/polyarb/clients/`）：

```text
[1. Gamma REST]  --> 发现活跃市场，拿到 question、endDate 和 yes/no 的 token_id
       ↓
[2. CLOB REST]   --> 批量拉取这些 token_id 的初始全量 L2 盘口（打底稿）
       ↓
[3. CLOB WS]     --> 订阅 wss://ws-subscriptions-clob.polymarket.com/ws/market
                     实时接收两种推送：
                     - event_type="book"         : 全量覆盖该 token 盘口
                     - event_type="price_change" : 局部增量修改（size=0 代表删档）
                     - 每 10 秒发送 "PING" 保活
       ↓
[4. LocalOrderBookStore + JsonlRecorder]
                     内存实时维护最新盘口 + 落盘 JSONL 供日后离线复盘
```

为什么量化工程都强调**先录制（Record），再回放（Replay）**？
因为真实市场行情转瞬即逝且不可重现；把 WebSocket 流录成 JSONL 文件，你就可以反复调整策略参数、费率、风控阈值，在完全相同的历史行情上做 A/B 对照实验！

---

## 4. 动手练手第 1 关 & 第 7 关（Exercises）

现在打开以下两个关卡亲手实践本课内容：
1. [exercises/ex01_orderbook_vwap.py](../../exercises/ex01_orderbook_vwap.py)：实现 `sort_orderbook_levels`（正确排序乱序的 bids/asks）与 `compute_buy_vwap`（沿卖盘逐档吃单计算 VWAP 滑点）。
2. [exercises/ex07_orderbook_delta.py](../../exercises/ex07_orderbook_delta.py)：实现 `MiniOrderBookStore.apply_delta` 与 `apply_ws_message`（处理 WebSocket 心跳、全量覆盖、`price_change` 增量更新与 `size=0` 删档状态机）。

完成后运行自动判题：

```bash
uv run pytest exercises/test_exercises.py -k "ex01 or ex07"
```

全部变绿后，进入 [第 03 课 · 单市场无风险套利](03_binary_arbitrage.md)！
