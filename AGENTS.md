# AGENTS.md

本仓库是一个面向**金融与 Polymarket 零基础、少量代码基础（由熟练开发者按需调整）**学习者的渐进式实战课程与纸面模拟交易工程。所有改动须遵守以下约定。

## 语言与术语规范
- **中文优先**：课程文档（`docs/`）、`README.md` 与代码注释均使用中文；代码标识符、类名、函数名使用英文。
- **术语中英对照**：首次出现的金融、量化与 Polymarket 专业术语（如 Order Book、VWAP、CTF、NegRisk、Leg Risk、Kelly Criterion）必须中英对照并给出大白话解释。

## 教学与交互规范
- **渐进式课程结构**：每章讲义按「大白话类比 → 中英术语定义 → 手算小例子 → CLI 运行验证 → 动手练手 → 新手踩坑点」组织，不跳过前置概念。
- **关键代码注释**：核心算法与领域模型（盘口排序、L2 吃单、费率、策略数学不等式、风控逻辑）需写明“为什么这样算”的中文注释。
- **统一交互形态**：交互入口统一使用 Rich 终端 CLI（`src/polyarb/cli.py`，命令 `polyarb`），不引入前端或 Web 框架。

## 安全、离线与目录隔离边界
- **只读与纸面边界**：仅调用 Polymarket 公开只读行情 API（Gamma / CLOB），配合纸面模拟盘；不引入钱包私钥管理或实盘下单逻辑。
- **离线可复现**：新增策略或课程实验必须配套离线样本（`data/fixtures/` 或 `data/rules/`），确保无网络环境可一键跑通。
- **参考实现与练手隔离**：
  - `src/polyarb/` 保持完整可运行的参考实现。
  - `exercises/` 保持 `NotImplementedError` TODO 骨架供学习者手写，不把参考答案直接填入 `exercises/`。

## 新增或修改课程的同步清单
新增课程或策略时，按需同步更新以下全部关联位置（缺一不算完成）：
1. **讲义**：在 `docs/lessons/` 新增或更新章节，编号保持连续递增。
2. **术语表**：引入新专业术语时，同步补充至 `docs/glossary.md`。
3. **练手关卡（如需要）**：在 `exercises/` 新增对应 TODO 文件，并在 `exercises/test_exercises.py` 与 `exercises/README.md` 补充自动判题与索引。
4. **文档与入口**：更新 `README.md` 学习路线表；如有新命令或参数，更新 `src/polyarb/cli.py` 与使用示例。
5. **测试**：在 `tests/` 补充单元测试或端到端回放/CLI 冒烟测试。

## 完成与验收标准
每次改动结束前必须验证通过：
- 主工程测试全绿且无告警：`uv run pytest tests/`（离线环境可用 `uv run --offline pytest tests/`）。
- 新增或修改的 `polyarb` CLI 子命令离线冒烟通过。
- 若修改了 `exercises/`，确认其判题测试在初始骨架下按预期报 `NotImplementedError`。
