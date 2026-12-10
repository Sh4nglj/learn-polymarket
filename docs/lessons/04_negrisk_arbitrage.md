# 第 04 课 · 多选一互斥套利（NegRisk Multi-Outcome Arb）

> **本课目标**：把第 03 课的二元套利推广到 $N$ 个互斥结果（Polymarket 最具特色的 **NegRisk** 事件），并看懂“全买 YES”与“全买 NO（溢价做空）”两种套利视角及两大高危实盘陷阱。

---

## 1. 概率论直觉：互斥且穷尽事件的概率和等于 1

在 Polymarket 上，大量热门大盘都是“多选一”事件，例如：
- “谁会赢得 2027 年冠军杯？” → 选项：`Alpha`、`Beta`、`Gamma`、`Other`
- “美联储本季度降息多少基点？” → 选项：`0 bps`、`25 bps`、`50 bps`、`75+ bps`

Polymarket 为每个子选项单独开了一个二元订单簿（例如“Alpha 夺冠？YES/NO”），并把它们归组为一个 **NegRisk Event**。

如果这 $N$ 个子选项满足**互斥且穷尽（Mutually Exclusive & Exhaustive）**，那么到期时**恰好有 1 个**选项结算为 YES（`$1`），其余 $N-1$ 个结算为 NO（`$1`）：
$$\sum_{i=1}^{N} P(\text{YES}_i) = 1.00$$

因为这 $N$ 个子市场是**各自独立挂单**的，CLOB 引擎不会自动跨 4 个甚至 20 个盘口帮你凑 `$1`，因此这里比单市场更容易出现短暂的结构性定价偏差！

---

## 2. 两种套利方向

### 方向 A：全买 YES（Long All-YES）
- **条件**：$\sum_{i=1}^{N} \text{ask}(\text{YES}_i) < \$1.00$
- **做法**：买入等份的 `YES_1, YES_2, ..., YES_N`。到期必有 1 个兑付 `$1.00`，稳赚差价！

#### 手算内置案例：`ev_2027_cup`（4 选 1 冠军杯）
在 `data/fixtures/sample_markets.json` 中：
- `Alpha YES` 卖一：`$0.42 × 100`
- `Beta YES` 卖一：`$0.28 × 80`
- `Gamma YES` 卖盘：**`$0.17 × 25`**，下一档 `$0.23 × 80`
- `Other YES` 卖一：`$0.08 × 120`

观察**木桶效应（Liquidity Bottleneck）**：
- 前 25 份总卖价 = `0.42 + 0.28 + 0.17 + 0.08 = $0.95` → 每份赚 `$0.05`，25 份共赚 `$1.25`。
- 第 26 份起，`Gamma` 卖一跳到了 `$0.23`！总卖价瞬间变成 `0.42 + 0.28 + 0.23 + 0.08 = $1.01 > $1.00` → **立即停手！**
- 虽然 Alpha/Beta/Other 都有上百份深度，但最冷门的 Gamma 只有 25 份，整笔套利被死死卡在 `25` 份！

### 方向 B：溢价套利（全卖 YES / 等价全买 NO）
当散户狂热追捧热门选项，导致 $\sum_{i=1}^{N} \text{bid}(\text{YES}_i) > \$1.00$ 时：
- 如果你去买齐全部 $N$ 个选项的 `NO_i`：
  - 由于最终必有 $N-1$ 个选项不发生，你的 $N$ 张 `NO` 里**必有 $N-1$ 张兑付 `$1.00`**，保底回款 `$(N-1)`！
  - 在互补盘口下 `ask(NO_i) ≈ 1 - bid(YES_i)`，所以总买入成本为：
    $$\sum_{i=1}^{N} \text{ask}(\text{NO}_i) \approx N - \sum_{i=1}^{N} \text{bid}(\text{YES}_i) < N - 1$$
  - 例如 4 个选项的 `NO` 卖价合计 `$2.94 < $3.00`，保底回款 `$3.00`，稳赚 `$0.06`！
- **NegRisk 合约的妙处（资金效率）**：
  - 直接全买 10 个 `NO` 需要锁住接近 `$9` 本金（只赚几美分，年化会被严重拉低）；
  - Polymarket 的 **NegRisk Adapter** 智能合约允许你把多个 `NO` **Convert（转换）** 成剩余选项的 `YES` + **退还大量 USDC 本金**，把 `$9` 本金压缩到 `$1` 以内！

---

## 3. 新手必避的 3 个致命陷阱

1. **非穷尽陷阱（Non-Exhaustive / Augmented NegRisk Trap）**：
   - 有些事件（如“2028 年大选提名人”）并没有包含 `Other（其他）` 选项，或者允许 Polymarket 官方在未来新参选人出现时**动态新增子市场**。
   - 如果你盲目把当前挂出来的 8 个候选人 YES 全买了，结果第 9 个黑马后来加入并获胜——**你的 8 张 YES 全部归零，100% 血本无归！**
   - 所以代码里的 `NegRiskEvent.is_exhaustive` 专门用于风控告警，实盘前必须人工核对官网规则。
2. **多腿单腿风险（Multi-Leg Risk）**：
   - 2 条腿套利时，假设额外腿失手概率是 15%，成功概率是 `85%`。
   - 如果是 10 条腿的 NegRisk 事件，9 条额外腿全部同时成交的概率骤降为 $0.85^9 \approx 23\%$！
   - 你在 `uv run polyarb demo` 里可以看到 4 腿 NegRisk 蒙特卡洛实验里，真实 EV 往往直接从正变负！
3. **尾部低价票的流动性黑洞**：
   - 价格 `$0.01 ~ $0.03` 的冷门选项通常深度极薄、价差极宽，一旦你只买齐了热门票而冷门票没买到，平仓止损的损耗极高。

---

## 4. 代码阅读与练手第 3 关

1. 阅读参考实现：[src/polyarb/strategies/negrisk.py](../../src/polyarb/strategies/negrisk.py)
2. 完成 [exercises/ex03_negrisk_arb.py](../../exercises/ex03_negrisk_arb.py)（实现 NegRisk 全买 YES 最优份数求解 + 非穷尽市场安全拦截）。
3. 跑测试验收：

```bash
uv run pytest exercises/test_exercises.py -k ex03
```

通关后，进入最体现概率论美感的 [第 05 课 · 跨市场逻辑与组合套利](05_logical_combinatorial_arb.md)！
