from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scanner.config import deep_get, load_config


PATTERN_TWO_B_BOTTOM = "2B底部假突破"
PATTERN_LOWER_SHADOW = "连续下影线"
DEFAULT_ENTRY_LAGS = (1, 2, 3, 5, 10)
DEFAULT_HOLD_DAYS = (1, 2, 3, 5, 10)


@dataclass(frozen=True)
class StockRecord:
    symbol: str
    yahoo_symbol: str
    company: str
    market: str
    sector: str
    industry: str
    country: str
    market_cap_b: float


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if pd.isna(value):
        return None
    raise TypeError(f"Object of type {type(value)!r} is not JSON serializable")


def _parse_int_list(text: str, default: tuple[int, ...]) -> list[int]:
    if not text:
        return list(default)
    values: list[int] = []
    for item in str(text).split(","):
        item = item.strip()
        if not item:
            continue
        value = int(item)
        if value > 0 and value not in values:
            values.append(value)
    return values or list(default)


def _clean_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()

    cleaned = frame.copy()
    cleaned.columns = [str(column).title() for column in cleaned.columns]
    expected = ["Open", "High", "Low", "Close", "Volume"]
    if any(column not in cleaned.columns for column in expected):
        return pd.DataFrame()
    if "Date" in cleaned.columns:
        cleaned["Date"] = pd.to_datetime(cleaned["Date"], errors="coerce")
        cleaned = cleaned.dropna(subset=["Date"]).set_index("Date")
    cleaned.index = pd.to_datetime(cleaned.index, errors="coerce")
    cleaned = cleaned[~cleaned.index.isna()]
    cleaned = cleaned.sort_index()
    cleaned = cleaned[~cleaned.index.duplicated(keep="last")]
    for column in expected:
        cleaned[column] = pd.to_numeric(cleaned[column], errors="coerce")
    cleaned = cleaned.dropna(subset=["Open", "High", "Low", "Close"])
    return cleaned


def _read_cached_frame(path: Path) -> pd.DataFrame:
    try:
        frame = pd.read_csv(path, parse_dates=["Date"]).set_index("Date")
    except Exception:
        return pd.DataFrame()
    return _clean_frame(frame)


def _pct_mode_bucket(values: pd.Series, width: float = 0.01) -> tuple[str, float, int]:
    clean = pd.to_numeric(values, errors="coerce").dropna()
    if clean.empty:
        return ("-", float("nan"), 0)

    bucket_index = np.floor(clean.to_numpy(dtype=float) / width).astype(int)
    counts = pd.Series(bucket_index).value_counts().sort_values(ascending=False)
    mode_index = int(counts.index[0])
    lower = mode_index * width
    upper = lower + width
    label = f"{lower:.0%}~{upper:.0%}"
    center = lower + width / 2
    return label, center, int(counts.iloc[0])


def _candle_body_ratio(open_prices: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        ratios = np.abs(close - open_prices) / (high - low)
    return np.where(np.isfinite(ratios), ratios, 0.0)


def load_universe(path: Path) -> list[StockRecord]:
    frame = pd.read_csv(path)
    records: list[StockRecord] = []
    for _, row in frame.iterrows():
        symbol = str(row.get("symbol", "")).strip().upper()
        yahoo_symbol = str(row.get("yahoo_symbol", symbol)).strip()
        if not symbol or not yahoo_symbol:
            continue
        market_cap = pd.to_numeric(row.get("market_cap"), errors="coerce")
        market_cap_b = float(market_cap) / 1_000_000_000 if not pd.isna(market_cap) else float(row.get("market_cap_b", 0) or 0)
        records.append(
            StockRecord(
                symbol=symbol,
                yahoo_symbol=yahoo_symbol,
                company=str(row.get("name", row.get("company", ""))).strip(),
                market=str(row.get("exchange", row.get("market", "NASDAQ"))).strip().upper() or "NASDAQ",
                sector=str(row.get("sector", "")).strip(),
                industry=str(row.get("industry", "")).strip(),
                country=str(row.get("country", "")).strip(),
                market_cap_b=market_cap_b,
            )
        )
    return records


def detect_two_b_bottom_events(data: pd.DataFrame, stock: StockRecord, params: dict[str, Any]) -> list[dict[str, Any]]:
    settings = params.get("two_b", {})
    consolidation_days = int(settings.get("consolidation_days", 8))
    max_box_range = float(settings.get("max_box_range_pct", 0.08))
    break_pct = float(settings.get("break_pct", 0.01))
    reentry_buffer = float(settings.get("reentry_buffer_pct", 0.002))
    min_body_ratio = float(settings.get("min_body_pct", 0.45))
    min_break_body_ratio = float(settings.get("min_break_body_pct", min_body_ratio))
    min_reentry_body_ratio = float(settings.get("min_reentry_body_pct", min_body_ratio))

    if len(data) < consolidation_days + 12:
        return []

    dates = pd.to_datetime(data.index)
    open_prices = data["Open"].to_numpy(dtype=float)
    high = data["High"].to_numpy(dtype=float)
    low = data["Low"].to_numpy(dtype=float)
    close = data["Close"].to_numpy(dtype=float)
    body_ratio = _candle_body_ratio(open_prices, high, low, close)

    high_series = pd.Series(high)
    low_series = pd.Series(low)
    box_high_roll = high_series.rolling(consolidation_days, min_periods=consolidation_days).max().shift(1).to_numpy()
    box_low_roll = low_series.rolling(consolidation_days, min_periods=consolidation_days).min().shift(1).to_numpy()
    break_indices = np.arange(consolidation_days, len(data) - 1)
    if len(break_indices) == 0:
        return []

    box_high_values = box_high_roll[break_indices]
    box_low_values = box_low_roll[break_indices]
    reference_values = close[break_indices - 1]
    box_range_values = (box_high_values - box_low_values) / reference_values
    base_mask = (
        np.isfinite(box_high_values)
        & np.isfinite(box_low_values)
        & np.isfinite(reference_values)
        & (reference_values > 0)
        & (box_low_values > 0)
        & (box_high_values > box_low_values)
        & (box_range_values > 0)
        & (box_range_values <= max_box_range)
    )
    broke_down = low[break_indices] <= box_low_values * (1 - break_pct)
    break_is_large_bearish = (
        (close[break_indices] < open_prices[break_indices])
        & (body_ratio[break_indices] >= min_break_body_ratio)
    )
    closed_down = close[break_indices] < box_low_values * (1 - reentry_buffer)
    reentry_idx = break_indices + 1
    reentry_is_large_bullish = (
        (close[reentry_idx] > open_prices[reentry_idx])
        & (body_ratio[reentry_idx] >= min_reentry_body_ratio)
    )
    gap_up = open_prices[reentry_idx] > close[break_indices] * (1 + reentry_buffer)
    engulfed_break_body = close[reentry_idx] >= open_prices[break_indices] * (1 + reentry_buffer)
    reentry_not_far_above = close[reentry_idx] <= box_high_values * 1.04
    gap_open_not_far_above = open_prices[reentry_idx] <= box_high_values * 1.04
    returned_to_box_by_close = (close[reentry_idx] >= box_low_values * (1 + reentry_buffer)) & reentry_not_far_above
    returned_to_box_by_gap = (
        gap_up
        & (open_prices[reentry_idx] >= box_low_values * (1 + reentry_buffer))
        & gap_open_not_far_above
    )
    reentered_up = engulfed_break_body & (returned_to_box_by_close | returned_to_box_by_gap)
    valid_indices = break_indices[
        base_mask
        & broke_down
        & break_is_large_bearish
        & closed_down
        & reentry_is_large_bullish
        & reentered_up
        & reentry_not_far_above
    ]

    rows: list[dict[str, Any]] = []
    for break_idx in valid_indices:
        signal_idx = int(break_idx + 1)
        box_high = float(box_high_roll[break_idx])
        box_low = float(box_low_roll[break_idx])
        rows.append(
            {
                "pattern": PATTERN_TWO_B_BOTTOM,
                "symbol": stock.symbol,
                "company": stock.company,
                "market": stock.market,
                "sector": stock.sector,
                "industry": stock.industry,
                "country": stock.country,
                "market_cap_b": stock.market_cap_b,
                "kline_interval": "1d",
                "signal_index": signal_idx,
                "signal_date": dates[signal_idx].date().isoformat(),
                "source_start_date": dates[break_idx - consolidation_days].date().isoformat(),
                "source_end_date": dates[signal_idx].date().isoformat(),
                "rule_detail": "大阴跌破箱体后大阳反包回区间",
                "box_low": box_low,
                "box_high": box_high,
                "box_range_pct": (box_high - box_low) / float(close[break_idx - 1]),
                "break_date": dates[break_idx].date().isoformat(),
                "break_low": float(low[break_idx]),
                "break_close": float(close[break_idx]),
                "break_body_pct": float(body_ratio[break_idx]),
                "reentry_open": float(open_prices[signal_idx]),
                "reentry_close": float(close[signal_idx]),
                "reentry_body_pct": float(body_ratio[signal_idx]),
                "source_file": "",
            }
        )
    return rows


def detect_lower_shadow_events(data: pd.DataFrame, stock: StockRecord, params: dict[str, Any]) -> list[dict[str, Any]]:
    settings = params.get("shadow_streak", {})
    days = int(settings.get("days", 4))
    min_shadow_pct = float(settings.get("min_shadow_pct", 0.5))
    allowed_misses = max(0, int(settings.get("allowed_misses", 1)))
    required_days = max(1, days - allowed_misses)
    if len(data) < days + 10:
        return []

    dates = pd.to_datetime(data.index)
    open_prices = data["Open"].to_numpy(dtype=float)
    high = data["High"].to_numpy(dtype=float)
    low = data["Low"].to_numpy(dtype=float)
    close = data["Close"].to_numpy(dtype=float)
    ranges = high - low
    with np.errstate(divide="ignore", invalid="ignore"):
        lower_ratio = (np.minimum(open_prices, close) - low) / ranges
    lower_ratio = np.where(np.isfinite(lower_ratio), lower_ratio, np.nan)
    qualified = lower_ratio > min_shadow_pct

    rows: list[dict[str, Any]] = []
    for end_idx in range(days - 1, len(data)):
        start_idx = end_idx - days + 1
        window_mask = qualified[start_idx : end_idx + 1]
        qualified_count = int(np.count_nonzero(window_mask))
        if qualified_count < required_days:
            continue
        ratios = lower_ratio[start_idx : end_idx + 1]
        qualified_ratios = ratios[window_mask]
        rows.append(
            {
                "pattern": PATTERN_LOWER_SHADOW,
                "symbol": stock.symbol,
                "company": stock.company,
                "market": stock.market,
                "sector": stock.sector,
                "industry": stock.industry,
                "country": stock.country,
                "market_cap_b": stock.market_cap_b,
                "kline_interval": "1d",
                "signal_index": end_idx,
                "signal_date": dates[end_idx].date().isoformat(),
                "source_start_date": dates[start_idx].date().isoformat(),
                "source_end_date": dates[end_idx].date().isoformat(),
                "rule_detail": f"{days}根中{qualified_count}根下影线>{min_shadow_pct:.0%}",
                "shadow_window_days": days,
                "qualified_shadow_days": qualified_count,
                "required_shadow_days": required_days,
                "avg_shadow_pct": float(np.nanmean(qualified_ratios)),
                "min_observed_shadow_pct": float(np.nanmin(qualified_ratios)),
                "source_file": "",
            }
        )
    return rows


def apply_nonoverlap(events: pd.DataFrame, min_gap_by_pattern: dict[str, int]) -> pd.DataFrame:
    if events.empty:
        return events.copy()
    keep: list[int] = []
    for (symbol, pattern), group in events.sort_values(["symbol", "pattern", "signal_index"]).groupby(["symbol", "pattern"]):
        gap = int(min_gap_by_pattern.get(pattern, 3))
        last_kept = -10**9
        for idx, row in group.iterrows():
            current = int(row["signal_index"])
            if current - last_kept >= gap:
                keep.append(idx)
                last_kept = current
    return events.loc[keep].sort_values(["pattern", "signal_date", "symbol"]).reset_index(drop=True)


def add_outcomes(events: pd.DataFrame, frames: dict[str, pd.DataFrame], entry_lags: list[int], hold_days: list[int]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    if events.empty:
        return pd.DataFrame()

    for _, event in events.iterrows():
        data = frames.get(str(event["symbol"]))
        if data is None or data.empty:
            continue
        signal_idx = int(event["signal_index"])
        for lag in entry_lags:
            entry_idx = signal_idx + lag
            if entry_idx >= len(data):
                continue
            entry_open = float(data["Open"].iloc[entry_idx])
            if entry_open <= 0 or pd.isna(entry_open):
                continue
            for hold in hold_days:
                exit_idx = entry_idx + hold - 1
                if exit_idx >= len(data):
                    continue
                exit_close = float(data["Close"].iloc[exit_idx])
                ret = exit_close / entry_open - 1 if entry_open > 0 else np.nan
                rows.append(
                    {
                        "pattern": event["pattern"],
                        "symbol": event["symbol"],
                        "company": event["company"],
                        "market": event["market"],
                        "sector": event.get("sector", ""),
                        "kline_interval": event["kline_interval"],
                        "signal_date": event["signal_date"],
                        "source_start_date": event["source_start_date"],
                        "source_end_date": event["source_end_date"],
                        "entry_lag_days": lag,
                        "entry_date": data.index[entry_idx].date().isoformat(),
                        "hold_days": hold,
                        "exit_date": data.index[exit_idx].date().isoformat(),
                        "entry_open": entry_open,
                        "exit_close": exit_close,
                        "return_pct": ret,
                        "win": bool(ret > 0),
                    }
                )
    return pd.DataFrame(rows)


def summarize_outcomes(outcomes: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    if outcomes.empty:
        return pd.DataFrame()

    for (pattern, lag, hold), group in outcomes.groupby(["pattern", "entry_lag_days", "hold_days"], sort=True):
        values = pd.to_numeric(group["return_pct"], errors="coerce").dropna()
        if values.empty:
            continue
        wins = values > 0
        mode_label, mode_center, mode_count = _pct_mode_bucket(values)
        pos_label, pos_center, pos_count = _pct_mode_bucket(values[values > 0])
        rows.append(
            {
                "pattern": pattern,
                "entry_lag_days": int(lag),
                "hold_days": int(hold),
                "n": int(values.count()),
                "win_rate": float(wins.mean()),
                "avg_return": float(values.mean()),
                "median_return": float(values.median()),
                "mode_return_bucket": mode_label,
                "mode_return_center": mode_center,
                "mode_return_count": mode_count,
                "mode_return_share": mode_count / int(values.count()),
                "mode_positive_bucket": pos_label,
                "mode_positive_center": pos_center,
                "mode_positive_count": pos_count,
                "p25": float(values.quantile(0.25)),
                "p75": float(values.quantile(0.75)),
            }
        )
    return pd.DataFrame(rows).sort_values(["pattern", "hold_days", "win_rate"], ascending=[True, True, False])


def best_entry_table(summary: pd.DataFrame, preferred_hold_days: int) -> pd.DataFrame:
    if summary.empty:
        return pd.DataFrame()
    subset = summary[summary["hold_days"] == preferred_hold_days].copy()
    if subset.empty:
        subset = summary.copy()
    subset["rank"] = subset.groupby("pattern")["win_rate"].rank(method="first", ascending=False)
    return subset[subset["rank"] == 1].drop(columns=["rank"]).sort_values("pattern").reset_index(drop=True)


def write_report_markdown(
    output_dir: Path,
    summary: pd.DataFrame,
    best_entries: pd.DataFrame,
    cases: pd.DataFrame,
    settings: dict[str, Any],
) -> Path:
    def pct(value: Any) -> str:
        if pd.isna(value):
            return "-"
        return f"{float(value) * 100:.1f}%"

    lines: list[str] = [
        "# 2B底部与连续下影线历史复盘报告",
        "",
        f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 技术摘要",
        "",
        f"- 样本使用 `{settings['universe_path']}` 与 `{settings['cache_dir']}` 中的 10 年日线缓存，K线周期为日线 `1d`。",
        "- 形态确认日按收盘后可见处理；`entry_lag_days=1` 表示确认后下一个交易日开盘买入，`hold_days=5` 表示持有 5 个交易日至收盘。",
        "- 收益率众数按 1 个百分点宽度分箱统计；连续收益率精确值几乎不会重复，所以报告使用“众数组距”。",
        "",
        "## 最优买入日（按 5 日持有胜率排序）",
        "",
    ]
    if best_entries.empty:
        lines.append("没有足够样本。")
    else:
        lines.append("| 形态 | 确认后第几天买入 | 持有天数 | 样本数 | 上涨概率 | 平均收益 | 中位收益 | 收益率众数组距 | 上涨样本众数组距 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|")
        for _, row in best_entries.iterrows():
            lines.append(
                "| {pattern} | D+{lag} | {hold} | {n} | {win} | {avg} | {med} | {mode} | {pos_mode} |".format(
                    pattern=row["pattern"],
                    lag=int(row["entry_lag_days"]),
                    hold=int(row["hold_days"]),
                    n=int(row["n"]),
                    win=pct(row["win_rate"]),
                    avg=pct(row["avg_return"]),
                    med=pct(row["median_return"]),
                    mode=row["mode_return_bucket"],
                    pos_mode=row["mode_positive_bucket"],
                )
            )
    lines.extend(
        [
            "",
            "## 全部统计表",
            "",
            "| 形态 | 买入日 | 持有 | 样本数 | 上涨概率 | 平均收益 | 中位收益 | 收益率众数组距 | 众数占比 | 上涨样本众数组距 |",
            "|---|---:|---:|---:|---:|---:|---:|---|---:|---|",
        ]
    )
    for _, row in summary.iterrows():
        lines.append(
            "| {pattern} | D+{lag} | {hold} | {n} | {win} | {avg} | {med} | {mode} | {share} | {pos_mode} |".format(
                pattern=row["pattern"],
                lag=int(row["entry_lag_days"]),
                hold=int(row["hold_days"]),
                n=int(row["n"]),
                win=pct(row["win_rate"]),
                avg=pct(row["avg_return"]),
                med=pct(row["median_return"]),
                mode=row["mode_return_bucket"],
                share=pct(row["mode_return_share"]),
                pos_mode=row["mode_positive_bucket"],
            )
        )
    lines.extend(
        [
            "",
            "## 案例出处样例",
            "",
            "完整案例见 `case_sources.csv`。下表列出每个形态最近 20 条。",
            "",
            "| 形态 | 股票 | 公司 | 市场 | 发生时间 | K线周期 | 样本K线区间 | 规则细节 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    case_sample = cases.sort_values(["pattern", "signal_date"], ascending=[True, False]).groupby("pattern").head(20)
    for _, row in case_sample.iterrows():
        lines.append(
            f"| {row['pattern']} | {row['symbol']} | {row['company']} | {row['market']} | {row['signal_date']} | "
            f"{row['kline_interval']} | {row['source_start_date']} 至 {row['source_end_date']} | {row['rule_detail']} |"
        )
    lines.extend(
        [
            "",
            "## 口径与限制",
            "",
            "- 本报告是历史回测统计，不含滑点、佣金和真实可成交量约束。",
            "- 为降低同一股票连续触发造成的重复计数，2B 事件同股票同形态间隔至少 3 个交易日；下影线事件间隔至少为影线窗口天数。",
            "- 本次只统计日线周期；4小时周期需要单独拉取 4h 历史数据后复跑。",
        ]
    )
    path = output_dir / "pattern_outcome_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    params = dict(deep_get(config, "patterns", {}))
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    universe_path = Path(args.universe_csv)
    cache_dir = Path(args.cache_dir)
    stocks = load_universe(universe_path)
    if args.max_symbols and args.max_symbols > 0:
        stocks = stocks[: args.max_symbols]

    raw_events: list[dict[str, Any]] = []
    frames_by_symbol: dict[str, pd.DataFrame] = {}
    coverage_rows: list[dict[str, Any]] = []
    for stock in stocks:
        cache_path = cache_dir / f"{stock.yahoo_symbol.replace('/', '_')}_{args.period}_{args.provider}.csv"
        data = _read_cached_frame(cache_path)
        if data.empty:
            continue
        frames_by_symbol[stock.symbol] = data
        coverage_rows.append(
            {
                "symbol": stock.symbol,
                "company": stock.company,
                "market": stock.market,
                "rows": len(data),
                "start_date": data.index.min().date().isoformat(),
                "end_date": data.index.max().date().isoformat(),
                "source_file": str(cache_path.resolve()),
            }
        )
        for row in detect_two_b_bottom_events(data, stock, params):
            row["source_file"] = str(cache_path.resolve())
            raw_events.append(row)
        for row in detect_lower_shadow_events(data, stock, params):
            row["source_file"] = str(cache_path.resolve())
            raw_events.append(row)

    raw = pd.DataFrame(raw_events)
    if raw.empty:
        raise RuntimeError("No pattern events detected from the selected cache.")

    shadow_days = int(params.get("shadow_streak", {}).get("days", 4))
    events = apply_nonoverlap(
        raw,
        {
            PATTERN_TWO_B_BOTTOM: int(args.two_b_min_gap_days),
            PATTERN_LOWER_SHADOW: int(args.shadow_min_gap_days or shadow_days),
        },
    )
    entry_lags = _parse_int_list(args.entry_lags, DEFAULT_ENTRY_LAGS)
    hold_days = _parse_int_list(args.hold_days, DEFAULT_HOLD_DAYS)
    outcomes = add_outcomes(events, frames_by_symbol, entry_lags, hold_days)
    summary = summarize_outcomes(outcomes)
    best_entries = best_entry_table(summary, args.preferred_hold_days)

    raw_path = output_dir / "events_raw.csv"
    cases_path = output_dir / "case_sources.csv"
    outcomes_path = output_dir / "outcomes.csv"
    summary_path = output_dir / "summary.csv"
    best_path = output_dir / "best_entries.csv"
    coverage_path = output_dir / "coverage.csv"
    payload_path = output_dir / "report_payload.json"

    pd.DataFrame(coverage_rows).to_csv(coverage_path, index=False, encoding="utf-8-sig")
    raw.to_csv(raw_path, index=False, encoding="utf-8-sig")
    events.to_csv(cases_path, index=False, encoding="utf-8-sig")
    outcomes.to_csv(outcomes_path, index=False, encoding="utf-8-sig")
    summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
    best_entries.to_csv(best_path, index=False, encoding="utf-8-sig")
    report_md = write_report_markdown(
        output_dir,
        summary,
        best_entries,
        events,
        {
            "universe_path": str(universe_path.resolve()),
            "cache_dir": str(cache_dir.resolve()),
        },
    )
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "config": {
            "period": args.period,
            "provider": args.provider,
            "entry_lags": entry_lags,
            "hold_days": hold_days,
            "preferred_hold_days": args.preferred_hold_days,
            "kline_interval": "1d",
            "patterns": {
                "two_b": params.get("two_b", {}),
                "shadow_streak": params.get("shadow_streak", {}),
            },
        },
        "coverage": {
            "universe_count": len(stocks),
            "symbols_with_history": len(frames_by_symbol),
            "raw_event_count": int(len(raw)),
            "nonoverlap_event_count": int(len(events)),
            "outcome_rows": int(len(outcomes)),
            "start_date": min(row["start_date"] for row in coverage_rows) if coverage_rows else None,
            "end_date": max(row["end_date"] for row in coverage_rows) if coverage_rows else None,
        },
        "paths": {
            "coverage": str(coverage_path.resolve()),
            "events_raw": str(raw_path.resolve()),
            "case_sources": str(cases_path.resolve()),
            "outcomes": str(outcomes_path.resolve()),
            "summary": str(summary_path.resolve()),
            "best_entries": str(best_path.resolve()),
            "report_markdown": str(report_md.resolve()),
        },
        "summary": summary.to_dict(orient="records"),
        "best_entries": best_entries.to_dict(orient="records"),
        "case_sample": events.sort_values(["pattern", "signal_date"], ascending=[True, False]).groupby("pattern").head(50).to_dict(orient="records"),
    }
    payload_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest 2B bottom and lower-shadow pattern entry timing.")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--universe-csv", default="output/two_b_backtest_full_nasdaq_10y/universe.csv")
    parser.add_argument("--cache-dir", default="output/two_b_backtest_full_nasdaq_10y/cache")
    parser.add_argument("--output-dir", default="output/pattern_outcome_report")
    parser.add_argument("--period", default="10y")
    parser.add_argument("--provider", default="nasdaq")
    parser.add_argument("--entry-lags", default="1,2,3,5,10")
    parser.add_argument("--hold-days", default="1,2,3,5,10")
    parser.add_argument("--preferred-hold-days", type=int, default=5)
    parser.add_argument("--two-b-min-gap-days", type=int, default=3)
    parser.add_argument("--shadow-min-gap-days", type=int, default=0)
    parser.add_argument("--max-symbols", type=int, default=0)
    args = parser.parse_args()
    result = run(args)
    print(json.dumps(result["coverage"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
