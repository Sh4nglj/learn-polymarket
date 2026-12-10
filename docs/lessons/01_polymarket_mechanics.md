# 第 01 课 · Polymarket 核心机制：CTF、Split/Merge 与互补订单簿

> **本课目标**：弄清 Polymarket 底层到底是怎么运作的——为什么 `1 YES + 1 NO` 可以随时和 `$1 USDC` 互相转换？以及为什么在真实活跃市场上，简单的 `ask(YES) + ask(NO) < $1` 其实并没有想象中那么多？

---

## 1. 钱和票从哪来？条件代币框架（CTF）与 Split / Merge

在普通赌场里，是庄家跟你对赌；而 Polymarket **不是庄家**，它只是一个撮合买卖双方的交易所（CLOB）+ 一套公开透明的区块链智能合约（**CTF, Conditional Token Framework**）。

CTF 合约只干两件极简但神奇的事：

1. **铸造（Split）**：任何人都可以把 `$1.00 USDC` 锁进智能合约，合约立刻吐给你 **`1 YES + 1 NO`**。
2. **合并（Merge）**：任何人只要手里同时集齐了 **`1 YES + 1 NO`**，**不需要等到事件到期**，随时可以塞回智能合约，合约立刻退还你 **`$1.00 USDC`**！

### 为什么 Split / Merge 是套利者的核武器？
回头想想第 00 课提到的“锁仓 2 年年化只有 2.6%”的问题：
- 如果你在盘口上花 `$0.45` 买了 1 个 YES，又花 `$0.50` 买了 1 个 NO（共花 `$0.95`）：
  - **不懂 Merge 的新手**：傻傻干等到 2 年后结算才拿回 `$1.00`。
  - **懂 Merge 的套利者**：买齐后几秒钟内就在 Polygon 链上调用 `Merge`（花约 `$0.01~$0.03` Gas），**立刻把 `$1.00` 现金抽回来**，继续去抢下一个套利机会！资金周转率天差地别。
- 反过来，如果市场狂热，大家抢着买 YES（买一 `$0.64`）同时又有人高价买 NO（买一 `$0.40`），买一价之和 `0.64 + 0.40 = $1.04 > $1.00`：
  - **懂 Split 的套利者**：拿 `$1.00` USDC 调用 `Split` 铸造出 `1 YES + 1 NO`，转身按 `$0.64` 卖掉 YES、按 `$0.40` 卖掉 NO，瞬间落袋 `$0.04`！

---

## 2. 颠覆直觉的核心机制：互补订单簿（Complementary Orderbook）

很多刚写完第一个扫描脚本的同学都会问一个经典问题：
> “我拉了 50 个热门市场的盘口，为什么几乎每个市场都是 `best_ask(YES) + best_ask(NO) ≈ 1.01 ~ 1.03`，怎么极少见到 `< 1.00` 的？”

因为 Polymarket 的撮合引擎有一个非常聪明的设计：**YES 盘口和 NO 盘口不是彼此隔离的，而是互为镜像的！**

用简单数学想一下：
- 假设张三挂单：**“我想以 `$0.60` 买入 1 份 YES”**（`BUY YES @ 0.60`）。
- 与此同时，李四挂单：**“我想以 `$0.40` 买入 1 份 NO”**（`BUY NO @ 0.40`）。
- 撮合引擎一看：张三出 `$0.60` + 李四出 `$0.40` = 刚好凑齐 `$1.00`！
- 引擎直接自动帮他俩凑 `$1.00` 铸造出 `1 YES + 1 NO`，把 YES 给张三，NO 给李四，直接成交！

推论（极其重要）：
- 在 Polymarket 上，**`买 YES @ p`** 在经济上完全等价于 **`卖 NO @ (1 - p)`**。
- 因此，NO 的卖一价（`ask(NO)`）天然会贴近 `1 - bid(YES)`！
- 代入算一下：
  $$\text{ask}(YES) + \text{ask}(NO) \approx \text{ask}(YES) + (1 - \text{bid}(YES)) = 1 + \underbrace{(\text{ask}(YES) - \text{bid}(YES))}_{\text{Spread} \ge 0} \ge 1.00$$

**恍然大悟了吧！**
单市场里之所以大部分时间没有 `YES + NO < 1`，是因为 Polymarket 引擎本身就充当了自动跨盘口套利者。
那么套利机会到底从哪来？主要有四大来源：
1. **瞬间微结构错价 / 订单簿延迟**：极端波动下，不同价位档或跨盘口撮合瞬间出现短暂失衡。
2. **多选一 NegRisk 事件（第 04 课）**：4 个、10 个、30 个子市场各自独立挂单，撮合引擎**不会**自动帮你在 10 个子市场之间凑 `$1`！这里是结构性套利高发地。
3. **跨市场逻辑约束（第 05 课）**：`BTC > $120k` 和 `BTC > $100k` 是两个完全独立的市场，引擎根本不懂它们之间的数学逻辑关系！
4. **做市点差与概率定价偏差（第 06 课）**：主动挂限价单（Maker）吃点差，或用更准确的概率模型做 `+EV` 交易。

---

## 3. 代码映射：看看 Polymarket 数据长什么样

> 如果对源码中的 `BaseModel`、`Field`、`@field_validator`、`@property` 等 Python 语法不熟，可以先花 5 分钟翻阅 [Python 语法导读（Python Primer）](../python_primer.md)。

打开 [src/polyarb/models.py](../../src/polyarb/models.py)，重点阅读这三个模型：
- `PriceLevel`：单个挂单档位（`price` 在 `[0, 1]`，`size > 0`）。
- `OrderBook`：包含 `bids`（强制降序）和 `asks`（强制升序），并提供 `best_bid`、`best_ask`、`spread`、`apply_delta`。
- `BinaryMarket`：每个二元市场有两个独立的 `token_id`：`yes_token_id` 和 `no_token_id`。

> **真实 API 踩坑点（重要）**：
> Polymarket 官方 CLOB `/book` 接口返回的 `bids` 和 `asks` **并不是永远按最优价排在第 0 个的**！如果你直接取 `raw["bids"][0]` 当买一价，可能会拿到 `$0.01` 的地板价导致策略算出离谱的假套利！所以我们的 `OrderBook` 用 Pydantic validator 在构造时强制排好序。

---

## 4. 实践验证

对比查看同一个市场（美联储降息）的 YES 和 NO 盘口，并加上 `--mirror` 观察叠加互补盘口后的**有效合成深度（Effective Depth）**：

```bash
uv run polyarb book --token-id tok_fomc_yes --buy-shares 40
uv run polyarb book --token-id tok_fomc_no --buy-shares 40
uv run polyarb book --token-id tok_fomc_yes --buy-shares 80 --mirror
```

（合成逻辑参考 [src/polyarb/engine/matcher.py](../../src/polyarb/engine/matcher.py) 中的 `build_effective_orderbook`。）

手工算一算：
- `tok_fomc_yes` 卖一 = `$0.45`（40 份）
- `tok_fomc_no` 卖一 = `$0.50`（50 份）
- 两者卖一之和 = `$0.95 < $1.00`，前 40 份每套毛利 `$0.05`！
- 如果现在把购买量拉大到 100 份会怎样？下一课我们进入 L2 深度微结构与实时行情流！

进入 [第 02 课 · 订单簿微结构、费率与实时行情流](02_orderbook_l2_and_feeds.md)。
