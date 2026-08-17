from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from collections import Counter
from pathlib import Path
import time
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from scanner.charts import make_tradingview_chart_html
from scanner.config import deep_get, load_config
from scanner.data_sources import StockInfo, build_universe, fetch_ohlcv_batch
from scanner.patterns import (
    DEFAULT_ENABLED_PATTERNS,
    PATTERN_OPTIONS,
    PatternSignal,
    normalize_enabled_patterns,
    scan_patterns,
)
from scanner.scan import signals_to_frame, summarize_data_freshness, write_signals


DEFAULT_CONFIRM_DAYS = 3


def clamp_confirm_days(value: Any) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = DEFAULT_CONFIRM_DAYS
    return max(1, min(3, days))


@st.cache_data(ttl=60 * 60, show_spinner=False)
def cached_universe(
    min_market_cap: float,
    max_symbols: int | None,
    exclude_countries: tuple[str, ...],
    china_name_keywords: tuple[str, ...],
    timeout: int,
    sources: tuple[str, ...],
    screener_exchanges: tuple[str, ...],
) -> list[StockInfo]:
    return build_universe(
        min_market_cap=min_market_cap,
        max_symbols=max_symbols,
        exclude_countries=list(exclude_countries),
        china_name_keywords=list(china_name_keywords),
        timeout=timeout,
        sources=list(sources),
        screener_exchanges=list(screener_exchanges),
    )


@st.cache_data(ttl=15 * 60, show_spinner=False)
def cached_histories(
    symbols: tuple[str, ...],
    period: str,
    interval: str,
    batch_size: int,
    pause_seconds: float,
    retries: int,
    provider: str,
    timeout: int,
    workers: int,
    refresh_key: int,
) -> dict[str, pd.DataFrame]:
    return fetch_ohlcv_batch(
        list(symbols),
        period=period,
        interval=interval,
        batch_size=batch_size,
        pause_seconds=pause_seconds,
        retries=retries,
        provider=provider,
        timeout=timeout,
        workers=workers,
    )


def schedule_page_refresh(refresh_seconds: int) -> None:
    refresh_ms = max(10, refresh_seconds) * 1000
    components.html(
        f"""
        <script>
        window.setTimeout(function() {{
            window.parent.location.reload();
        }}, {refresh_ms});
        </script>
        """,
        height=0,
    )


def build_runtime_config(base_config: dict[str, Any]) -> dict[str, Any]:
    config = deepcopy(base_config)
    config.setdefault("universe", {})
    config.setdefault("data", {})
    config.setdefault("patterns", {})
    config.setdefault("chart", {})

    with st.sidebar:
        st.header("扫描参数")
        min_market_cap_b = st.number_input(
            "最低市值（亿美元）",
            min_value=0.0,
            max_value=50_000.0,
            value=float(deep_get(config, "universe.min_market_cap", 0)) / 100_000_000,
            step=10.0,
        )
        max_symbols = st.slider(
            "最多扫描股票数（0=不限制）",
            min_value=0,
            max_value=6000,
            value=int(deep_get(config, "universe.max_symbols", 0) or 0),
            step=100,
            help="设为 0 时不限制数量，会扫描所有满足最低市值等条件的股票。",
        )
        interval_value = str(deep_get(config, "data.interval", "1d")).casefold()
        timeframe_options = {"日线": "1d", "4小时": "4h"}
        default_timeframe = "4小时" if interval_value in {"4h", "4hr", "4hour", "4hours"} else "日线"
        timeframe = st.selectbox(
            "筛选K线",
            list(timeframe_options),
            index=list(timeframe_options).index(default_timeframe),
        )
        period = st.selectbox("K线周期", ["1y", "2y", "5y"], index=["1y", "2y", "5y"].index(str(deep_get(config, "data.period", "2y"))))
        default_enabled = normalize_enabled_patterns(
            deep_get(config, "patterns.default_enabled", DEFAULT_ENABLED_PATTERNS)
        )
        enabled = st.multiselect(
            "形态",
            PATTERN_OPTIONS,
            default=[pattern for pattern in PATTERN_OPTIONS if pattern in default_enabled],
        )

        st.divider()
        monitor_default = st.query_params.get("monitor") == "1" or bool(deep_get(config, "monitor.enabled_by_default", False))
        monitor_enabled = st.toggle(
            "实时监控",
            value=monitor_default,
            key="monitor_enabled",
            help="按固定周期自动重新扫描并刷新结果。",
        )
        refresh_seconds = st.number_input(
            "刷新间隔（秒）",
            min_value=30,
            max_value=3600,
            value=int(deep_get(config, "monitor.refresh_seconds", 300)),
            step=30,
        )
        write_output = st.checkbox(
            "每轮写入CSV",
            value=bool(deep_get(config, "monitor.write_output", True)),
        )
        output_path = st.text_input(
            "监控CSV路径",
            value=str(deep_get(config, "monitor.output_path", "output/signals_live.csv")),
        )

        st.divider()
        lookback_days = st.slider("形态回看交易日", 90, 360, int(deep_get(config, "patterns.lookback_days", 180)), step=10)
        confirm_days = st.slider(
            "近期确认交易日",
            1,
            3,
            clamp_confirm_days(deep_get(config, "patterns.confirm_days", DEFAULT_CONFIRM_DAYS)),
            step=1,
        )
        min_score = st.slider("最低评分", 0, 100, 45, step=5)

        with st.expander("高级阈值", expanded=False):
            config["patterns"]["breakout_buffer_pct"] = st.number_input(
                "颈线突破缓冲",
                min_value=0.0,
                max_value=0.08,
                value=float(deep_get(config, "patterns.breakout_buffer_pct", 0.01)),
                step=0.002,
                format="%.3f",
            )
            config["patterns"].setdefault("two_b", {})
            config["patterns"]["two_b"]["consolidation_days"] = st.slider(
                "2B盘整天数",
                4,
                20,
                int(deep_get(config, "patterns.two_b.consolidation_days", 8)),
            )
            config["patterns"]["two_b"]["max_box_range_pct"] = st.number_input(
                "2B箱体最大宽度",
                min_value=0.01,
                max_value=0.20,
                value=float(deep_get(config, "patterns.two_b.max_box_range_pct", 0.08)),
                step=0.005,
                format="%.3f",
            )
            config["patterns"]["two_b"]["break_pct"] = st.number_input(
                "2B突破/跌破幅度",
                min_value=0.0,
                max_value=0.10,
                value=float(deep_get(config, "patterns.two_b.break_pct", 0.01)),
                step=0.002,
                format="%.3f",
            )
            config["patterns"]["two_b"]["max_break_pct"] = st.number_input(
                "2B最大刺穿深度",
                min_value=0.0,
                max_value=0.20,
                value=float(deep_get(config, "patterns.two_b.max_break_pct", 0.05)),
                step=0.005,
                format="%.3f",
                help="限制假突破不能离开箱体太远，底部看最低价，顶部看最高价。",
            )
            config["patterns"]["two_b"]["min_body_pct"] = st.number_input(
                "2B大阴/大阳实体比例",
                min_value=0.10,
                max_value=0.90,
                value=float(deep_get(config, "patterns.two_b.min_body_pct", 0.45)),
                step=0.05,
                format="%.2f",
            )
            config["patterns"].setdefault("shadow_streak", {})
            shadow_days = st.slider(
                "连续影线天数",
                3,
                10,
                int(deep_get(config, "patterns.shadow_streak.days", 4)),
            )
            config["patterns"]["shadow_streak"]["days"] = shadow_days
            shadow_bars = st.number_input(
                "影线连续K线根数（0=按交易日换算）",
                min_value=0,
                max_value=40,
                value=int(deep_get(config, "patterns.shadow_streak.bars", 0) or 0),
                step=1,
                help="4小时周期建议直接填4，表示最近连续4根4H K线；填0则沿用 days 设置。",
            )
            config["patterns"]["shadow_streak"]["bars"] = int(shadow_bars) or None
            bars_per_day = 2 if timeframe_options[timeframe] == "4h" else 1
            shadow_window = int(shadow_bars) or shadow_days * bars_per_day
            config["patterns"]["shadow_streak"]["allowed_misses"] = st.slider(
                "影线允许不满足根数",
                0,
                max(0, shadow_window - 1),
                min(int(deep_get(config, "patterns.shadow_streak.allowed_misses", 0)), max(0, shadow_window - 1)),
            )
            config["patterns"]["shadow_streak"]["min_shadow_pct"] = st.number_input(
                "影线占实体比例(每根须>此比例)",
                min_value=0.10,
                max_value=5.00,
                value=float(deep_get(config, "patterns.shadow_streak.min_shadow_pct", 0.50)),
                step=0.05,
                format="%.2f",
            )
            config["patterns"]["shadow_streak"]["shadow_dominance_ratio"] = st.number_input(
                "下影须大于上影倍数(下影>上影×)",
                min_value=1.00,
                max_value=5.00,
                value=float(deep_get(config, "patterns.shadow_streak.shadow_dominance_ratio", 1.0)),
                step=0.10,
                format="%.2f",
            )
            config["patterns"]["shadow_streak"]["level_tolerance_pct"] = st.number_input(
                "实体支撑/压力位对齐容差",
                min_value=0.0,
                max_value=0.20,
                value=float(deep_get(config, "patterns.shadow_streak.level_tolerance_pct", 0.015)),
                step=0.005,
                format="%.3f",
                help="下影线比较各根K线实体低点；上影线比较实体高点。",
            )
            config["patterns"]["shadow_streak"]["sideways_tolerance_pct"] = st.number_input(
                "实体中点横盘容差",
                min_value=0.0,
                max_value=0.20,
                value=float(deep_get(config, "patterns.shadow_streak.sideways_tolerance_pct", 0.02)),
                step=0.005,
                format="%.3f",
            )
            config["patterns"]["shadow_streak"]["tip_tolerance_pct"] = st.number_input(
                "影线尖端对齐容差",
                min_value=0.0,
                max_value=0.20,
                value=float(deep_get(config, "patterns.shadow_streak.tip_tolerance_pct", 0.015)),
                step=0.005,
                format="%.3f",
            )
            config["patterns"]["shadow_streak"]["max_body_range_pct"] = st.number_input(
                "实体占整根K线最大比例",
                min_value=0.0,
                max_value=1.0,
                value=float(deep_get(config, "patterns.shadow_streak.max_body_range_pct", 0.45)),
                step=0.05,
                format="%.2f",
            )
            config["patterns"]["two_b"]["min_break_body_pct"] = st.number_input(
                "2B突破K线实体比例",
                min_value=0.10,
                max_value=0.95,
                value=float(deep_get(config, "patterns.two_b.min_break_body_pct", 0.45)),
                step=0.05,
                format="%.2f",
            )
            config["patterns"]["two_b"]["min_reentry_body_pct"] = st.number_input(
                "2B确认K线实体比例",
                min_value=0.10,
                max_value=0.95,
                value=float(deep_get(config, "patterns.two_b.min_reentry_body_pct", 0.45)),
                step=0.05,
                format="%.2f",
            )
            config["patterns"]["two_b"]["min_reentry_box_position"] = st.number_input(
                "2B确认回箱体位置",
                min_value=0.50,
                max_value=0.95,
                value=float(deep_get(config, "patterns.two_b.min_reentry_box_position", 0.55)),
                step=0.05,
                format="%.2f",
                help="底部确认收盘需位于箱体上半区；顶部按镜像逻辑要求位于下半区。",
            )
            config["patterns"]["two_b"]["max_trend_slope_pct"] = st.number_input(
                "2B箱体最大趋势斜率",
                min_value=0.0,
                max_value=0.20,
                value=float(deep_get(config, "patterns.two_b.max_trend_slope_pct", 0.035)),
                step=0.005,
                format="%.3f",
            )
            config["patterns"]["two_b"]["max_directional_bars"] = st.number_input(
                "2B箱体连续同向K线上限",
                min_value=1,
                max_value=20,
                value=int(deep_get(config, "patterns.two_b.max_directional_bars", 5)),
                step=1,
            )
            config["patterns"]["two_b"]["min_box_contraction"] = st.number_input(
                "2B箱体后半段最小收缩比例",
                min_value=0.0,
                max_value=0.80,
                value=float(deep_get(config, "patterns.two_b.min_box_contraction", 0.0)),
                step=0.05,
                format="%.2f",
                help="设为0表示不强制收缩；例如0.20表示后半段波动至少收缩20%。",
            )
            config["patterns"]["two_b"]["max_reentry_extension_pct"] = st.number_input(
                "2B回箱体允许的外扩",
                min_value=0.0,
                max_value=0.20,
                value=float(deep_get(config, "patterns.two_b.max_reentry_extension_pct", 0.04)),
                step=0.005,
                format="%.3f",
            )
            config["patterns"]["two_b"]["max_reentry_bars"] = st.slider(
                "2B突破后最多确认K线",
                1,
                max(1, int(confirm_days)),
                max(1, min(int(deep_get(config, "patterns.two_b.max_reentry_bars", 1)), max(1, int(confirm_days)))),
                step=1,
            )
            config["patterns"]["shadow_streak"]["min_close_location"] = st.number_input(
                "收盘位置过滤（相对高低点）",
                min_value=0.0,
                max_value=1.0,
                value=float(deep_get(config, "patterns.shadow_streak.min_close_location", 0.55)),
                step=0.05,
                format="%.2f",
                help="下影要求收盘在上方区域；上影自动反向要求收盘在下方区域。",
            )

    config["universe"]["min_market_cap"] = min_market_cap_b * 100_000_000
    config["universe"]["max_symbols"] = max_symbols or None
    config["data"]["period"] = period
    config["data"]["interval"] = timeframe_options[timeframe]
    config["patterns"]["lookback_days"] = lookback_days
    config["patterns"]["confirm_days"] = confirm_days
    config["_enabled_patterns"] = normalize_enabled_patterns(enabled)
    config["_min_score"] = min_score
    config["_monitor_enabled"] = monitor_enabled
    config["_refresh_seconds"] = int(refresh_seconds)
    config["_write_output"] = write_output
    config["_output_path"] = output_path
    return config


def run_scan(config: dict[str, Any], refresh_key: int = 0) -> tuple[list[StockInfo], dict[str, pd.DataFrame], list[PatternSignal]]:
    universe = cached_universe(
        min_market_cap=float(deep_get(config, "universe.min_market_cap", 0)),
        max_symbols=deep_get(config, "universe.max_symbols", None),
        exclude_countries=tuple(deep_get(config, "universe.exclude_countries", [])),
        china_name_keywords=tuple(deep_get(config, "universe.china_name_keywords", [])),
        timeout=int(deep_get(config, "data.request_timeout_seconds", 30)),
        sources=tuple(deep_get(config, "universe.sources", ["us_common"])),
        screener_exchanges=tuple(deep_get(config, "universe.screener_exchanges", ["NASDAQ", "NYSE", "AMEX"])),
    )
    histories = cached_histories(
        symbols=tuple(stock.yahoo_symbol for stock in universe),
        period=str(deep_get(config, "data.period", "2y")),
        interval=str(deep_get(config, "data.interval", "1d")),
        batch_size=int(deep_get(config, "data.batch_size", 60)),
        pause_seconds=float(deep_get(config, "data.pause_seconds", 0.75)),
        retries=int(deep_get(config, "data.download_retries", 2)),
        provider=str(deep_get(config, "data.provider", "nasdaq")),
        timeout=int(deep_get(config, "data.request_timeout_seconds", 30)),
        workers=int(deep_get(config, "data.nasdaq_workers", 4)),
        refresh_key=refresh_key,
    )

    signals: list[PatternSignal] = []
    progress = st.progress(0, text="扫描形态")
    enabled_patterns = config.get("_enabled_patterns")
    if enabled_patterns is None:
        enabled_patterns = set(DEFAULT_ENABLED_PATTERNS)
    pattern_params = dict(deep_get(config, "patterns", {}))
    pattern_params["kline_interval"] = str(deep_get(config, "data.interval", "1d"))

    for index, stock in enumerate(universe, start=1):
        frame = histories.get(stock.yahoo_symbol)
        if frame is not None and not frame.empty:
            stock_signals = scan_patterns(frame, stock.symbol, pattern_params, enabled_patterns=enabled_patterns)
            for signal in stock_signals:
                signal.details.setdefault("data_provider", str(deep_get(config, "data.provider", "nasdaq")))
                signal.details.setdefault("kline_interval", str(deep_get(config, "data.interval", "1d")))
            signals.extend(stock_signals)
        if index % 5 == 0 or index == len(universe):
            progress.progress(index / max(len(universe), 1), text=f"扫描形态 {index}/{len(universe)}")
    progress.empty()

    signals.sort(key=lambda item: item.score, reverse=True)
    return universe, histories, signals


def persist_monitor_output(
    universe: list[StockInfo],
    signals: list[PatternSignal],
    output_path: str,
    min_score: int,
) -> Path | None:
    results = signals_to_frame(signals, universe)
    if not results.empty:
        results = results[results["score"] >= min_score].copy()
    return write_signals(results, output_path)


def render_data_status(
    freshness: dict[str, Any],
    universe_size: int,
    histories_size: int,
    exchange_counts: dict[str, int] | None = None,
) -> None:
    col1, col2, col3, col4, col5 = st.columns(5)
    # This is the historical-price provider, not the exchange universe.
    col1.metric("行情接口", str(freshness.get("provider", "-")).upper())
    col2.metric("股票池", universe_size)
    col3.metric("有K线", histories_size)
    col4.metric("最新K线", freshness.get("latest_bar_date") or "-")
    col5.metric("滞后天数", "-" if freshness.get("age_days") is None else freshness.get("age_days"))

    if exchange_counts:
        breakdown = "、".join(
            f"{exchange}: {count}"
            for exchange, count in sorted(exchange_counts.items())
        )
        st.caption(f"股票池交易所构成：{breakdown}（行情接口为 NASDAQ，不代表只扫描 NASDAQ 股票）")

    if freshness.get("is_stale"):
        st.warning(f"数据校验：{freshness.get('status')}")
    else:
        st.success(f"数据校验：{freshness.get('status')}，检查时间 {freshness.get('checked_at')}")

    lagging_symbols = freshness.get("lagging_symbols") or []
    if lagging_symbols:
        preview = ", ".join(lagging_symbols[:20])
        suffix = "..." if len(lagging_symbols) > 20 else ""
        st.caption(f"落后于最新K线日期的股票：{preview}{suffix}")


def render_results(
    universe: list[StockInfo],
    histories: dict[str, pd.DataFrame],
    signals: list[PatternSignal],
    min_score: int,
    last_updated: str | None = None,
    output_path: str | None = None,
    freshness: dict[str, Any] | None = None,
) -> None:
    if freshness:
        exchange_counts = Counter((stock.exchange or "UNKNOWN").upper() for stock in universe)
        render_data_status(freshness, len(universe), len(histories), dict(exchange_counts))

    results = signals_to_frame(signals, universe)
    if results.empty:
        st.warning("没有筛选到符合条件的股票。")
        return

    results = results[results["score"] >= min_score].copy()
    if results.empty:
        st.warning("没有达到当前最低评分的信号。")
        return

    stock_lookup = {stock.symbol: stock for stock in universe}
    filtered_signals = [signal for signal in signals if signal.score >= min_score]

    col1, col2 = st.columns(2)
    col1.metric("信号数", len(results))
    col2.metric("扫描时间", last_updated or "-")
    if output_path:
        st.caption(f"最新CSV：{output_path}")

    display_columns = [
        "symbol",
        "market",
        "company",
        "pattern",
        "direction",
        "status",
        "score",
        "latest_bar_date",
        "data_provider",
        "kline_interval",
        "market_cap_b",
        "sector",
        "industry",
        "detected_at",
    ]
    st.dataframe(
        results[[column for column in display_columns if column in results.columns]],
        use_container_width=True,
        hide_index=True,
    )

    labels = [
        f"{signal.symbol} | {signal.pattern} | {signal.status} | {signal.score:.1f}"
        for signal in filtered_signals
    ]
    selected_label = st.selectbox("K线图", labels)
    selected_index = labels.index(selected_label)
    selected_signal = filtered_signals[selected_index]
    selected_stock = stock_lookup[selected_signal.symbol]
    frame = histories.get(selected_stock.yahoo_symbol)

    if frame is None or frame.empty:
        st.error("该股票没有可用K线数据。")
        return

    same_symbol_signals = [signal for signal in filtered_signals if signal.symbol == selected_signal.symbol]
    chart_config = load_config()
    chart_days = int(deep_get(chart_config, "chart.days", 220))
    chart_height = int(deep_get(chart_config, "chart.height", 720))
    chart_html = make_tradingview_chart_html(
        frame=frame,
        symbol=selected_signal.symbol,
        signals=same_symbol_signals,
        company_name=selected_stock.name,
        days=chart_days,
        height=chart_height,
    )
    components.html(chart_html, height=chart_height + 2, scrolling=False)

    st.download_button(
        "下载CSV",
        data=results.to_csv(index=False, encoding="utf-8-sig"),
        file_name="us_stock_pattern_signals.csv",
        mime="text/csv",
    )


def main() -> None:
    st.set_page_config(page_title="美股K线形态扫描", layout="wide")
    st.title("美股K线形态扫描")
    st.caption("覆盖 NASDAQ、NYSE、AMEX 美股普通股，并补充道琼斯、标普500成分股；已默认排除中概股，支持日线/4小时K线筛选。免费行情源可能延迟。")

    base_config = load_config()
    config = build_runtime_config(base_config)
    monitor_enabled = bool(config.get("_monitor_enabled"))
    refresh_seconds = int(config.get("_refresh_seconds", 300))
    if monitor_enabled:
        st.query_params["monitor"] = "1"
    elif st.query_params.get("monitor") == "1":
        del st.query_params["monitor"]

    refresh_key = int(time.time() // max(30, refresh_seconds)) if monitor_enabled else int(time.time())

    start_requested = st.sidebar.button("开始扫描", type="primary", use_container_width=True)
    if monitor_enabled:
        st.sidebar.success("实时监控运行中")
        schedule_page_refresh(refresh_seconds)

    if start_requested or monitor_enabled:
        with st.spinner("获取股票池和K线数据"):
            universe, histories, signals = run_scan(config, refresh_key=refresh_key)
        last_updated = datetime.now().strftime("%H:%M:%S")
        freshness = summarize_data_freshness(
            histories,
            provider=str(deep_get(config, "data.provider", "nasdaq")),
            max_stale_calendar_days=int(deep_get(config, "data.max_stale_calendar_days", 4)),
        )
        saved_path: Path | None = None
        if bool(config.get("_write_output")):
            saved_path = persist_monitor_output(
                universe,
                signals,
                str(config.get("_output_path", "output/signals_live.csv")),
                int(config["_min_score"]),
            )

        history = st.session_state.setdefault("monitor_history", [])
        history.append(
            {
                "time": last_updated,
                "signals": len([signal for signal in signals if signal.score >= int(config["_min_score"])]),
                "data_symbols": len(histories),
            }
        )
        keep_runs = int(deep_get(config, "monitor.keep_history_runs", 20))
        del history[:-keep_runs]

        st.session_state["scan_result"] = {
            "universe": universe,
            "histories": histories,
            "signals": signals,
            "min_score": int(config["_min_score"]),
            "last_updated": last_updated,
            "output_path": str(saved_path) if saved_path else None,
            "freshness": freshness,
        }

    result = st.session_state.get("scan_result")
    if result:
        render_results(
            universe=result["universe"],
            histories=result["histories"],
            signals=result["signals"],
            min_score=result["min_score"],
            last_updated=result.get("last_updated"),
            output_path=result.get("output_path"),
            freshness=result.get("freshness"),
        )
        history = st.session_state.get("monitor_history", [])
        if history:
            st.line_chart(pd.DataFrame(history).set_index("time")[["signals", "data_symbols"]])
    else:
        st.info("设置参数后开始扫描。")


if __name__ == "__main__":
    main()
