"""
Rich 终端 CLI：零基础学习 Polymarket 套利的一站式命令行实验室。

常用命令：
- `polyarb demo`     ：离线一键演示全套策略（含卖一幻觉 vs L2 VWAP 滑点 vs 费率 vs 单腿风险）
- `polyarb book`     ：可视化查看 L2 订单簿，并模拟不同份数吃单的滑点
- `polyarb scan`     ：连接 Polymarket 公开只读 API 实时扫描（支持 rest / ws 与代理）
- `polyarb record`   ：录制真实 WebSocket 盘口流为 JSONL 供复盘
- `polyarb replay`   ：在纸面模拟盘中回放 JSONL 行情流并输出战报
- `polyarb kelly`    ：二元事件期望值（EV）与凯利公式仓位计算器
- `polyarb mm-sim`   ：做市点差 vs 逆向选择（Adverse Selection）对比模拟器
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

from polyarb.clients import ClobRestClient, ClobWsClient, GammaClient, JsonlRecorder, LocalOrderBookStore
from polyarb.engine import (
    FeeMode,
    FeeModel,
    LegRiskConfig,
    PaperAccount,
    ReplayEngine,
    build_effective_orderbook,
    run_leg_risk_monte_carlo,
    simulate_market_order,
)
from polyarb.fixtures import DEFAULT_REPLAY_PATH, load_offline_dataset
from polyarb.models import ArbOpportunity, OrderBook, Side
from polyarb.strategies import (
    detect_logical_arbs,
    kelly_binary_bet,
    scan_binary_markets,
    scan_negrisk_events,
    simulate_inventory_skew_market_maker,
    simulate_naive_market_maker,
)

app = typer.Typer(help="Polymarket 预测市场套利零基础学习与模拟交易 CLI", no_args_is_help=True)
console = Console()


def _build_fee_model(fee_mode: str, flat_bps: float, quad_rate: float, gas_usd: float) -> FeeModel:
    mode = FeeMode(fee_mode)
    return FeeModel(
        mode=mode,
        flat_bps=flat_bps,
        quadratic_rate=quad_rate,
        gas_usd_per_arb=gas_usd,
    )


def _render_opportunities_table(opportunities: list[ArbOpportunity], title: str) -> Table:
    table = Table(title=title, show_lines=True)
    table.add_column("策略 (Strategy)", style="cyan", no_wrap=True)
    table.add_column("市场 / 组合", style="white")
    table.add_column("最优份数", justify="right", style="magenta")
    table.add_column("卖一毛利/份", justify="right", style="yellow")
    table.add_column("L2 净利/份", justify="right", style="green")
    table.add_column("占用本金", justify="right")
    table.add_column("保底净利润", justify="right", style="bold green")
    table.add_column("单次 ROI / 年化", justify="right", style="bright_cyan")

    if not opportunities:
        table.add_row("-", "当前未发现满足条件的套利机会", "-", "-", "-", "-", "-", "-")
        return table

    for opp in opportunities:
        apy_str = f" / {opp.annualized_apy * 100:.1f}% APY" if opp.annualized_apy is not None else " / 即时回笼"
        table.add_row(
            opp.strategy,
            opp.title,
            f"{opp.shares:.1f}",
            f"${opp.naive_top_profit_per_share:.4f}",
            f"${opp.net_profit_per_share:.4f}",
            f"${opp.capital_required_usd:.2f}",
            f"${opp.net_profit_usd:.2f}",
            f"{opp.roi * 100:.2f}%{apy_str}",
        )
    return table


def _render_orderbook_table(book: OrderBook, label: str = "") -> Table:
    title = f"L2 订单簿 · {label or book.token_id}"
    if book.best_bid is not None and book.best_ask is not None:
        title += f" (Bid={book.best_bid:.3f} / Ask={book.best_ask:.3f} / Spread={book.spread:.3f})"

    table = Table(title=title)
    table.add_column("买盘深度 (Bid Size)", justify="right", style="green")
    table.add_column("买价 (Bid)", justify="right", style="bold green")
    table.add_column("卖价 (Ask)", justify="right", style="bold red")
    table.add_column("卖盘深度 (Ask Size)", justify="right", style="red")

    depth = max(len(book.bids), len(book.asks), 1)
    for i in range(min(depth, 10)):
        bid = book.bids[i] if i < len(book.bids) else None
        ask = book.asks[i] if i < len(book.asks) else None
        table.add_row(
            f"{bid.size:.1f}" if bid else "-",
            f"${bid.price:.3f}" if bid else "-",
            f"${ask.price:.3f}" if ask else "-",
            f"{ask.size:.1f}" if ask else "-",
        )
    return table


# 离线一键演示全套策略：单市场、NegRisk、跨市场逻辑约束及单腿风险对比
@app.command()
def demo(
    fee_mode: str = typer.Option("zero", help="费率模式: zero / flat_bps / polymarket_quadratic"),
    gas_usd: float = typer.Option(0.02, help="单次套利估算链上 Gas（USDC）"),
) -> None:
    # 1. 加载本地离线教学样本（data/fixtures/sample_markets.json + sample_rules.yaml）与费用模型
    dataset = load_offline_dataset()
    fees = _build_fee_model(fee_mode, flat_bps=15.0, quad_rate=0.04, gas_usd=gas_usd)

    console.print(
        Panel.fit(
            "[bold cyan]learn-polymarket 离线教学实验室[/bold cyan]\n"
            f"费率模式: [yellow]{fee_mode}[/yellow] | 链上 Gas: [yellow]${gas_usd:.2f}[/yellow]\n"
            "重点观察：[bold]卖一毛利/份[/bold]（新手直觉）与 [bold]L2 净利/份[/bold]（真实滑点+费用）的差距！",
            title="PolyArb Demo",
        )
    )

    # 2. 依次运行三大套利扫描器：单市场、NegRisk 多选一、跨市场逻辑约束
    binary_opps = scan_binary_markets(dataset.binary_markets, dataset.books, fee_model=fees, now=dataset.timestamp)
    negrisk_opps = scan_negrisk_events(dataset.negrisk_events, dataset.books, fee_model=fees, now=dataset.timestamp)
    logical_opps = detect_logical_arbs(
        dataset.logical_rules, dataset.markets_by_id, dataset.books, fee_model=fees, now=dataset.timestamp
    )
    all_opps = binary_opps + negrisk_opps + logical_opps
    console.print(_render_opportunities_table(all_opps, title="离线样本扫描结果（含 L2 深度最优规模求解）"))

    # 展示关键风险提示
    for opp in all_opps:
        if opp.warnings:
            console.print(f"[bold yellow]风险提示 · {opp.title}:[/bold yellow]")
            for w in opp.warnings:
                console.print(f"  - {w}")

    # 重点教学实验：对第一个单市场和 NegRisk 机会跑单腿风险蒙特卡洛仿真
    if all_opps:
        mc_table = Table(title="单腿成交风险（Leg Risk）蒙特卡洛实验（每条额外腿 15% 失手率，500 次模拟）")
        mc_table.add_column("机会", style="white")
        mc_table.add_column("腿数", justify="right")
        mc_table.add_column("完整成交率", justify="right", style="cyan")
        mc_table.add_column("理想单次净利", justify="right", style="green")
        mc_table.add_column("含单腿风险真实 EV", justify="right")
        mc_table.add_column("最坏一次盈亏", justify="right", style="red")

        cfg = LegRiskConfig(enabled=True, miss_prob_per_extra_leg=0.15, recovery_mode="unwind", seed=42)
        for opp in [binary_opps[0], negrisk_opps[0]] if (binary_opps and negrisk_opps) else all_opps[:2]:
            summary = run_leg_risk_monte_carlo(opp, books=dataset.books, config=cfg, trials=500)
            ev_style = "bold green" if summary.is_positive_ev else "bold red"
            mc_table.add_row(
                opp.title,
                str(len(opp.legs)),
                f"{summary.success_rate * 100:.1f}%",
                f"${summary.ideal_pnl_usd:.2f}",
                f"[{ev_style}]${summary.expected_pnl_usd:.2f}[/{ev_style}]",
                f"${summary.worst_pnl_usd:.2f}",
            )
        console.print(mc_table)
        console.print(
            "[dim]提示：试着运行 `uv run polyarb demo --fee-mode polymarket_quadratic` 或 `uv run polyarb replay --leg-risk` 看收益变化！[/dim]"
        )


# 查看单个代币的 L2 订单簿，并模拟吃单计算 VWAP 滑点（可选叠加互补盘口合成深度）
@app.command()
def book(
    token_id: str = typer.Option("tok_fomc_yes", help="查看的 token_id（默认使用离线样本 tok_fomc_yes）"),
    live: bool = typer.Option(False, help="是否从 Polymarket CLOB 公开 API 拉取真实实时盘口"),
    buy_shares: float = typer.Option(70.0, help="模拟主动买入的份数，用来演示 L2 逐档吃单与 VWAP 滑点"),
    mirror: bool = typer.Option(False, help="是否叠加互补代币（YES/NO 镜像）展示有效合成盘口深度"),
    proxy: Optional[str] = typer.Option(None, help="可选 HTTP 代理，如 http://127.0.0.1:7890"),
) -> None:
    dataset = None
    # 1. 根据 --live 开关决定从真实 CLOB API 拉盘口，还是读取本地离线样本
    if live:
        client = ClobRestClient(proxy=proxy)
        try:
            # asyncio.run(...) 用于在同步的 CLI 函数里启动异步网络请求协程
            ob = asyncio.run(client.fetch_orderbook(token_id))
        except Exception as exc:
            console.print(f"[bold red]拉取真实盘口失败：{exc}[/bold red]")
            console.print("[yellow]提示：请检查网络/代理（--proxy），或去掉 --live 使用离线样本学习。[/yellow]")
            raise typer.Exit(code=1)
    else:
        dataset = load_offline_dataset()
        if token_id not in dataset.books:
            console.print(f"[red]离线样本中未找到 token_id={token_id}[/red]")
            console.print(f"可用样本 token_id: {', '.join(dataset.books.keys())}")
            raise typer.Exit(code=1)
        ob = dataset.books[token_id]

    # 2. 展示 L2 盘口并模拟主动买入 buy_shares 份，算出真实 VWAP 滑点
    console.print(_render_orderbook_table(ob))
    fill = simulate_market_order(ob, Side.BUY, buy_shares)
    if fill.filled_shares == 0:
        console.print("[yellow]卖盘为空，无法成交。[/yellow]")
        return

    slip = fill.vwap - fill.top_price
    console.print(
        Panel(
            f"模拟主动买入 [bold]{buy_shares:.1f}[/bold] 份 → 实际成交 [bold]{fill.filled_shares:.1f}[/bold] 份"
            f"（穿透 [cyan]{fill.levels_consumed}[/cyan] 档卖盘）\n"
            f"- 卖一价（Top Ask）：[yellow]${fill.top_price:.4f}[/yellow]\n"
            f"- 真实成交均价（VWAP）：[bold magenta]${fill.vwap:.4f}[/bold magenta]（单份滑点 +${slip:.4f}）\n"
            f"- 最差成交档位：${fill.worst_price:.4f} | 总花费：${fill.total_notional_usd:.2f}",
            title="L2 吃单滑点诊断",
        )
    )

    # 3. 可选：叠加互补盘口（YES/NO 镜像）演示有效合成深度（Effective Depth）
    if mirror:
        if live or dataset is None:
            console.print("[yellow]提示：--mirror 合成深度演示当前仅支持离线样本模式（去掉 --live）。[/yellow]")
            return
        complement_id = None
        for m in dataset.markets_by_id.values():
            if m.yes_token_id == token_id:
                complement_id = m.no_token_id
                break
            if m.no_token_id == token_id:
                complement_id = m.yes_token_id
                break
        if complement_id is None or complement_id not in dataset.books:
            console.print(f"[yellow]离线样本中未找到 {token_id} 对应的互补代币盘口。[/yellow]")
            return

        effective = build_effective_orderbook(ob, dataset.books[complement_id])
        eff_fill = simulate_market_order(effective, Side.BUY, buy_shares)
        console.print(_render_orderbook_table(effective, label=f"{token_id} + 镜像({complement_id}) 合成盘口"))
        console.print(
            Panel(
                f"叠加互补盘口 [cyan]{complement_id}[/cyan] 镜像深度后：\n"
                f"- 原始卖盘总深度：{ob.total_ask_size:.1f} 份 → 合成卖盘总深度：[bold green]{effective.total_ask_size:.1f}[/bold green] 份\n"
                f"- 原始买入 {buy_shares:.1f} 份 VWAP：[yellow]${fill.vwap:.4f}[/yellow] → "
                f"合成盘口 VWAP：[bold magenta]${eff_fill.vwap:.4f}[/bold magenta]",
                title="互补订单簿合成深度对比（Effective Depth / Mirror Orderbook）",
            )
        )


# 连接 Polymarket 公开只读 API 扫描真实市场套利机会（零钱包、零下单风险）
@app.command()
def scan(
    mode: str = typer.Option("rest", help="实时模式：rest（单次/轮询快照）或 ws（WebSocket 实时流）"),
    limit: int = typer.Option(15, help="从 Gamma 拉取的活跃市场与 NegRisk 事件数量上限"),
    duration: float = typer.Option(20.0, help="ws 模式持续监听秒数"),
    fee_mode: str = typer.Option("zero", help="费率模式: zero / flat_bps / polymarket_quadratic"),
    proxy: Optional[str] = typer.Option(None, help="可选 HTTP 代理（Gamma/CLOB REST）"),
) -> None:
    fees = _build_fee_model(fee_mode, flat_bps=10.0, quad_rate=0.02, gas_usd=0.02)

    async def _run() -> None:
        # 第一步：用 Gamma API 获取活跃市场目录与对应的 yes/no token_id
        gamma = GammaClient(proxy=proxy)
        clob = ClobRestClient(proxy=proxy)
        console.print("[cyan]正在通过 Gamma API 拉取活跃市场与 NegRisk 事件...[/cyan]")
        markets = await gamma.fetch_active_markets(limit=limit)
        negrisk_events = await gamma.fetch_negrisk_events(limit=min(limit, 10))
        token_ids: list[str] = []
        for m in markets:
            token_ids.extend([m.yes_token_id, m.no_token_id])
        for ev in negrisk_events:
            for m in ev.markets:
                token_ids.extend([m.yes_token_id, m.no_token_id])

        # 第二步：通过 CLOB REST 批量拉取所有代币的初始 L2 订单簿快照
        console.print(
            f"已发现 [bold]{len(markets)}[/bold] 个二元市场、[bold]{len(negrisk_events)}[/bold] 个 NegRisk 事件，"
            f"共 [bold]{len(set(token_ids))}[/bold] 个结果代币，正在拉取 CLOB L2 盘口..."
        )
        books = await clob.fetch_orderbooks_batch(token_ids)

        def _scan_now(cur_books: dict[str, OrderBook]) -> list[ArbOpportunity]:
            b_opps = scan_binary_markets(markets, cur_books, fee_model=fees)
            n_opps = scan_negrisk_events(negrisk_events, cur_books, fee_model=fees)
            return sorted(b_opps + n_opps, key=lambda o: o.net_profit_usd, reverse=True)

        if mode == "rest":
            opps = _scan_now(books)
            console.print(_render_opportunities_table(opps, title="Polymarket 实时 REST 扫描结果"))
            if not opps:
                console.print(
                    "[dim]小知识：真实活跃市场的纯无风险套利窗口通常只有几十毫秒到几秒，"
                    "扫描为空非常正常——这也是为什么实盘需要 WebSocket 监听与更精细的策略！[/dim]"
                )
            return

        # WebSocket 实时增量盘口扫描模式
        store = LocalOrderBookStore()
        store.seed_books(books)
        ws_client = ClobWsClient()
        console.print(f"[cyan]正在订阅 CLOB WebSocket 实时盘口流（监听 {duration:.0f} 秒）...[/cyan]")
        with Live(_render_opportunities_table(_scan_now(store.books), "WebSocket 实时套利扫描面板"), refresh_per_second=4) as live:
            def _on_update(_touched: list[str], cur_books: dict[str, OrderBook]) -> None:
                opps = _scan_now(cur_books)
                live.update(
                    _render_opportunities_table(
                        opps,
                        title=f"WebSocket 实时套利扫描面板（已同步 {store.updates_applied} 次盘口增量）",
                    )
                )

            await ws_client.stream(token_ids[:60], store=store, on_update=_on_update, duration_seconds=duration)

    try:
        asyncio.run(_run())
    except Exception as exc:
        console.print(f"[bold red]实时扫描中断：{exc}[/bold red]")
        console.print("[yellow]如遇网络或地区访问限制，可配置 --proxy，或先运行 `uv run polyarb demo` 离线学习。[/yellow]")
        raise typer.Exit(code=1)


# 录制真实 Polymarket WebSocket 盘口流为 JSONL，供日后离线回放与策略调试
@app.command()
def record(
    output: Path = typer.Option(Path("data/recordings/session.jsonl"), help="录制输出 JSONL 文件路径"),
    limit: int = typer.Option(5, help="录制多少个高成交量活跃市场"),
    duration: float = typer.Option(30.0, help="录制时长（秒）"),
    proxy: Optional[str] = typer.Option(None, help="可选 HTTP 代理（用于初始 Gamma/CLOB 快照）"),
) -> None:

    async def _run() -> None:
        # 1. 拉取市场与初始 REST 快照作为回放起点（book_snapshot）
        gamma = GammaClient(proxy=proxy)
        clob = ClobRestClient(proxy=proxy)
        markets = await gamma.fetch_active_markets(limit=limit)
        token_ids = [tid for m in markets for tid in (m.yes_token_id, m.no_token_id)]
        initial_books = await clob.fetch_orderbooks_batch(token_ids)

        # 2. 把录制器挂到 LocalOrderBookStore 上：每次收到快照或 WS 增量，自动追加写入 JSONL 文件
        recorder = JsonlRecorder(output)
        store = LocalOrderBookStore(recorder=recorder)
        store.seed_books(initial_books)
        console.print(f"[cyan]已写入 {recorder.event_count} 条初始盘口快照，开始录制 WS 增量流（{duration:.0f}s）...[/cyan]")

        ws_client = ClobWsClient()
        await ws_client.stream(token_ids, store=store, duration_seconds=duration)
        console.print(f"[bold green]录制完成！共记录 {recorder.event_count} 条事件至 {output}[/bold green]")

    try:
        asyncio.run(_run())
    except Exception as exc:
        console.print(f"[bold red]录制失败：{exc}[/bold red]")
        raise typer.Exit(code=1)


# 在纸面模拟盘中回放 JSONL 行情流，体验滑点、锁仓与单腿风险对真实收益的影响
@app.command()
def replay(
    file: Path = typer.Option(DEFAULT_REPLAY_PATH, help="要回放的 JSONL 行情流文件（默认内置教学样本）"),
    cash: float = typer.Option(1000.0, help="纸面模拟盘初始本金（USDC）"),
    fee_mode: str = typer.Option("zero", help="费率模式: zero / flat_bps / polymarket_quadratic"),
    leg_risk: bool = typer.Option(False, help="是否开启单腿成交风险（Leg Risk）仿真"),
    miss_prob: float = typer.Option(0.20, help="开启单腿风险时，额外腿失手概率"),
    instant_merge: bool = typer.Option(True, help="是否假设支持链上 CTF Merge 即时回笼本金"),
) -> None:
    # 1. 加载离线市场元数据/规则，并初始化纸面模拟账户（设置初始本金、是否即时 Merge、单腿失手概率）
    dataset = load_offline_dataset()
    fees = _build_fee_model(fee_mode, flat_bps=15.0, quad_rate=0.04, gas_usd=0.02)
    account = PaperAccount(
        initial_cash_usd=cash,
        instant_merge=instant_merge,
        leg_risk=LegRiskConfig(enabled=leg_risk, miss_prob_per_extra_leg=miss_prob, seed=42),
    )

    # 2. 定义回调扫描器：ReplayEngine 每更新一帧盘口就调用一次 _scanner 寻找套利机会
    def _scanner(books: dict[str, OrderBook], ts: datetime) -> list[ArbOpportunity]:
        opps = scan_binary_markets(dataset.binary_markets, books, fee_model=fees, now=ts)
        opps += detect_logical_arbs(dataset.logical_rules, dataset.markets_by_id, books, fee_model=fees, now=ts)
        return opps

    # 3. 启动回放引擎，逐帧推进盘口并生成最终战报
    engine = ReplayEngine(account=account, scanner=_scanner, cooldown_seconds=5.0)
    report = engine.replay_file(file, settle_at_end=True)

    pnl_color = "bold green" if report.total_realized_pnl_usd >= 0 else "bold red"
    console.print(
        Panel(
            f"回放文件：[cyan]{file}[/cyan]\n"
            f"费率模式：[yellow]{fee_mode}[/yellow] | 单腿风险：[yellow]{'开启' if leg_risk else '关闭'}[/yellow] | "
            f"即时 Merge：[yellow]{'开启' if instant_merge else '关闭(锁仓)'}[/yellow]\n\n"
            f"初始本金：${report.initial_cash_usd:.2f} → 期末权益：[bold]${report.ending_equity_usd:.2f}[/bold]\n"
            f"累计净盈亏：[{pnl_color}]${report.total_realized_pnl_usd:+.2f} ({report.total_return_pct:+.2f}%)[/{pnl_color}] | "
            f"最大回撤：[red]{report.max_drawdown_pct:.2f}%[/red]\n"
            f"成交笔数：{report.trades_executed}（完整成交 {report.trades_full_fill} / 单腿失手 {report.trades_leg_failed}） | "
            f"累计手续费与 Gas：${report.total_fees_and_gas_usd:.2f}",
            title="纸面模拟盘回放战报（Paper Trading Report）",
        )
    )

    trade_table = Table(title="逐笔模拟成交明细")
    trade_table.add_column("时间", style="dim")
    trade_table.add_column("策略", style="cyan")
    trade_table.add_column("标的")
    trade_table.add_column("份数", justify="right")
    trade_table.add_column("占用本金", justify="right")
    trade_table.add_column("理想净利", justify="right", style="yellow")
    trade_table.add_column("实际盈亏", justify="right")
    trade_table.add_column("状态说明")

    for t in report.trades:
        c = "green" if t.realized_pnl_usd >= 0 else "red"
        trade_table.add_row(
            t.timestamp.strftime("%H:%M:%S"),
            t.strategy,
            t.title,
            f"{t.shares:.1f}",
            f"${t.capital_used_usd:.2f}",
            f"${t.ideal_profit_usd:.2f}",
            f"[{c}]${t.realized_pnl_usd:+.2f}[/{c}]",
            t.note,
        )
    console.print(trade_table)


# 计算二元预测市场正期望下注（+EV）的凯利最优仓位
@app.command()
def kelly(
    prob: float = typer.Option(0.65, help="你估计的事件真实发生概率 q（0~1）"),
    price: float = typer.Option(0.55, help="市场当前 YES 卖一价 p（0~1）"),
    bankroll: float = typer.Option(1000.0, help="总资金池（USDC）"),
    mult: float = typer.Option(0.5, help="凯利折扣系数（推荐 0.5 半凯利或 0.25 四分之一凯利）"),
) -> None:
    # 直接调用策略模块的二元凯利计算器
    res = kelly_binary_bet(prob, price, bankroll, kelly_multiplier=mult)
    color = "bold green" if res.has_positive_edge else "bold red"
    console.print(
        Panel(
            f"主观真实概率 q = [cyan]{res.true_prob:.1%}[/cyan] | 市场卖价 p = [yellow]${res.market_ask_price:.3f}[/yellow]\n"
            f"单份期望值 EV = q - p = [{color}]${res.ev_per_share:+.4f}[/{color}]（期望收益率 {res.ev_roi * 100:+.2f}%）\n"
            f"理论全凯利仓位 f* = (q-p)/(1-p) = [magenta]{res.full_kelly_fraction * 100:.2f}%[/magenta]\n"
            f"应用 {mult:.2f}x 分数凯利建议仓位：[bold]{res.applied_fraction * 100:.2f}%[/bold] → "
            f"投入 [bold green]${res.recommended_stake_usd:.2f}[/bold green]（约买 {res.recommended_shares:.1f} 份 YES）",
            title="凯利公式仓位计算器（Kelly Criterion）",
        )
    )


# 运行极简做市仿真，对比“平静市场”、“新闻频发市场”与“启用库存偏斜报价”的逆向选择与库存风险
@app.command(name="mm-sim")
def mm_sim(
    half_spread: float = typer.Option(0.02, help="单边挂单半价差（如 0.02 表示买卖价差共 4 美分）"),
    informed_prob: float = typer.Option(0.15, help="知情交易者出现概率（越高说明逆向选择越惨烈）"),
    steps: int = typer.Option(200, help="仿真步数"),
    skew: float = typer.Option(0.0005, help="库存偏斜系数 k（每持仓 1 份偏移报价中枢 k 美元）"),
) -> None:
    # 用相同随机种子运行三组对照实验：平静对称 vs 新闻频发对称 vs 新闻频发 + 线性库存偏斜
    calm = simulate_naive_market_maker(half_spread=half_spread, informed_flow_prob=0.02, steps=steps, seed=42)
    toxic = simulate_naive_market_maker(half_spread=half_spread, informed_flow_prob=informed_prob, steps=steps, seed=42)
    skewed = simulate_inventory_skew_market_maker(
        half_spread=half_spread,
        informed_flow_prob=informed_prob,
        steps=steps,
        seed=42,
        inventory_skew_per_share=skew,
    )

    table = Table(title="极简做市（Market Making）仿真：点差毛利 vs 逆向选择 vs 库存偏斜")
    table.add_column("市场环境 / 报价模式")
    table.add_column("噪声单", justify="right", style="green")
    table.add_column("知情单", justify="right", style="red")
    table.add_column("期末净库存", justify="right", style="cyan")
    table.add_column("点差毛利", justify="right", style="green")
    table.add_column("逆向选择损失", justify="right", style="red")
    table.add_column("纯交易净边际", justify="right")
    table.add_column("库存漂移(运气)", justify="right", style="dim")
    table.add_column("总盯市盈亏", justify="right")

    rows = [
        ("平静市场 (2% 知情单 · 对称)", calm),
        (f"新闻频发 ({informed_prob*100:.0f}% 知情单 · 对称)", toxic),
        (f"新闻频发 ({informed_prob*100:.0f}% 知情单 · 偏斜 k={skew})", skewed),
    ]
    for name, r in rows:
        edge_c = "bold green" if r.net_edge_usd >= 0 else "bold red"
        mtm_c = "green" if r.mark_to_market_pnl_usd >= 0 else "red"
        table.add_row(
            name,
            str(r.noise_fills),
            str(r.informed_fills),
            f"{r.ending_inventory:+.0f}",
            f"+${r.gross_spread_earned_usd:.2f}",
            f"-${r.adverse_selection_loss_usd:.2f}",
            f"[{edge_c}]${r.net_edge_usd:+.2f}[/{edge_c}]",
            f"${r.inventory_drift_pnl_usd:+.2f}",
            f"[{mtm_c}]${r.mark_to_market_pnl_usd:+.2f}[/{mtm_c}]",
        )
    console.print(table)
    console.print(
        "[dim]提示：重点观察【纯交易净边际】与【期末净库存】——开启线性库存偏斜（mid - k*inv）可主动把失衡库存拉回 0 附近！[/dim]"
    )


if __name__ == "__main__":
    app()
