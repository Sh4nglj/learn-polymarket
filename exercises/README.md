# 动手练手关卡（Hands-on Exercises）

主工程 `src/polyarb/` 已经提供了完整可运行的参考实现；而这里的 7 个独立关卡留空了核心量化算法与状态机逻辑（`NotImplementedError`），让你边学边亲手写一遍，再用 `pytest` 自动判题验证！

## 使用方式

```bash
# 查看当前全部关卡通过情况（初始为 7 个失败，等你逐一变绿）
uv run pytest exercises/

# 单独测试第 1 关
uv run pytest exercises/test_exercises.py -k ex01

# 单独测试第 2 关，以此类推（ex01 ~ ex07）
uv run pytest exercises/test_exercises.py -k ex02
```

## 关卡清单

| 关卡文件 | 对应课程 | 你将亲手实现的核心能力 | 参考对照代码 |
| :--- | :---: | :--- | :--- |
| `ex01_orderbook_vwap.py` | 第 01–02 课 | 订单簿正确排序 + L2 逐档吃单 VWAP 滑点计算 | `src/polyarb/models.py`, `src/polyarb/engine/matcher.py` |
| `ex02_binary_arb.py` | 第 03 课 | 单市场买齐套利最优份数 $Q^*$ 与保底净利润求解 | `src/polyarb/strategies/binary.py` |
| `ex03_negrisk_arb.py` | 第 04 课 | NegRisk 多选一互斥套利（木桶效应 + 非穷尽安全拦截） | `src/polyarb/strategies/negrisk.py` |
| `ex04_logical_arb.py` | 第 05 课 | 跨市场逻辑蕴含（$A \Rightarrow B$）与互斥套利检测 | `src/polyarb/strategies/logical.py` |
| `ex05_leg_risk_ev.py` | 第 06 课 | 多腿套利完整成交率与考虑单腿平仓止损后的真实 EV | `src/polyarb/engine/leg_risk.py` |
| `ex06_kelly_sizing.py` | 第 06 课 | 二元事件期望值（EV）与分数凯利最优仓位计算 | `src/polyarb/strategies/quant_intro.py` |
| `ex07_orderbook_delta.py` | 第 02 课 | WebSocket 全量快照覆盖、增量更新（Delta）与 `size=0` 删档状态机 | `src/polyarb/models.py`, `src/polyarb/clients/clob_ws.py` |

> 小建议：先尝试不看参考答案，对着每题注释里的公式和提示自己写；卡壳时再去翻对应的 `src/polyarb/` 源码！
