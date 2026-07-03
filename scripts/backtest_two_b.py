from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scanner.config import deep_get, load_config
from scanner.data_sources import StockInfo, build_universe, fetch_ohlcv_batch


HORIZONS = (1, 2, 3, 5, 10)


@dataclass(frozen=True)
class BacktestSettings:
    period: str
    min_gap_days: int
    round_trip_cost_bps: float
    max_symbols: int | None
    provider: str
    min_market_cap: float
    include_china_related: bool
    baseline_sample_per_symbol: int | None
    batch_size: int
    workers: int


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (pd.Timestamp,)):
        return value.date().isoformat()
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if pd.isna(value):
        return None
    raise TypeError(f"Object of type {type(value)!r} is not JSON serializable")


def _clean_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()

    cleaned = frame.copy()
    cleaned.columns = [str(column).title() for column in cleaned.columns]
    expected = ["Open", "High", "Low", "Close", "Volume"]
    if any(column not in cleaned.columns for column in expected):
        return pd.DataFrame()
    cleaned = cleaned.dropna(subset=["Open", "High", "Low", "Close"])
    cleaned = cleaned.sort_index()
    cleaned = cleaned[~cleaned.index.duplicated(keep="last")]
    for column in expected:
        cleaned[column] = pd.to_numeric(cleaned[column], errors="coerce")
    cleaned = cleaned.dropna(subset=["Open", "High", "Low", "Close"])
    return cleaned


def _candle_body_ratio(open_prices: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        ratios = np.abs(close - open_prices) / (high - low)
    return np.where(np.isfinite(ratios), ratios, 0.0)


def _read_cached_frame(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    try:
        frame = pd.read_csv(path, parse_dates=["Date"]).set_index("Date")
    except Exception:
        return pd.DataFrame()
    return _clean_frame(frame)


def _write_cached_frame(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    output = frame.reset_index().rename(columns={frame.index.name or "index": "Date"})
    if "Date" not in output.columns:
        output = output.rename(columns={output.columns[0]: "Date"})
    output.to_csv(path, index=False, encoding="utf-8-sig")


def fetch_histories_with_cache(
    symbols: list[str],
    config: dict[str, Any],
    settings: BacktestSettings,
    cache_dir: Path,
    refresh_cache: bool = False,
) -> dict[str, pd.DataFrame]:
    histories: dict[str, pd.DataFrame] = {}
    missing: list[str] = []

    for symbol in symbols:
        cache_path = cache_dir / f"{symbol.replace('/', '_')}_{settings.period}_{settings.provider}.csv"
        cached = pd.DataFrame() if refresh_cache else _read_cached_frame(cache_path)
        if cached.empty:
            missing.append(symbol)
        else:
            histories[symbol] = cached

    if missing:
        for start in range(0, len(missing), max(1, settings.batch_size)):
            batch = missing[start : start + max(1, settings.batch_size)]
            fetched = fetch_ohlcv_batch(
                symbols=batch,
                period=settings.period,
                interval=str(deep_get(config, "data.interval", "1d")),
                batch_size=settings.batch_size,
                pause_seconds=float(deep_get(config, "data.pause_seconds", 0.75)),
                retries=int(deep_get(config, "data.download_retries", 2)),
                provider=settings.provider,
                timeout=int(deep_get(config, "data.request_timeout_seconds", 30)),
                workers=settings.workers,
            )
            for symbol, frame in fetched.items():
                cleaned = _clean_frame(frame)
                if cleaned.empty:
                    continue
                histories[symbol] = cleaned
                cache_path = cache_dir / f"{symbol.replace('/', '_')}_{settings.period}_{settings.provider}.csv"
                _write_cached_frame(cache_path, cleaned)

    return histories


def detect_two_b_bottom_events(
    frame: pd.DataFrame,
    stock: StockInfo,
    params: dict[str, Any],
    max_horizon: int = max(HORIZONS),
) -> list[dict[str, Any]]:
    data = _clean_frame(frame)
    settings = params.get("two_b", {})
    consolidation_days = int(settings.get("consolidation_days", 8))
    max_box_range = float(settings.get("max_box_range_pct", 0.08))
    break_pct = float(settings.get("break_pct", 0.01))
    reentry_buffer = float(settings.get("reentry_buffer_pct", 0.002))
    require_close_outside = bool(settings.get("require_break_close_outside", False))
    min_body_ratio = float(settings.get("min_body_pct", 0.45))
    min_break_body_ratio = float(settings.get("min_break_body_pct", min_body_ratio))
    min_reentry_body_ratio = float(settings.get("min_reentry_body_pct", min_body_ratio))

    if len(data) < consolidation_days + 2 + max_horizon:
        return []

    rows: list[dict[str, Any]] = []
    dates = list(pd.to_datetime(data.index))
    open_prices = data["Open"].to_numpy(dtype=float)
    high = data["High"].to_numpy(dtype=float)
    low = data["Low"].to_numpy(dtype=float)
    close = data["Close"].to_numpy(dtype=float)
    volume = data["Volume"].to_numpy(dtype=float) if "Volume" in data else np.full(len(data), np.nan)
    body_ratio = _candle_body_ratio(open_prices, high, low, close)

    high_series = pd.Series(high)
    low_series = pd.Series(low)
    close_series = pd.Series(close)
    volume_series = pd.Series(volume)
    box_high_roll = high_series.rolling(consolidation_days, min_periods=consolidation_days).max().shift(1).to_numpy()
    box_low_roll = low_series.rolling(consolidation_days, min_periods=consolidation_days).min().shift(1).to_numpy()
    ma200 = close_series.rolling(200, min_periods=200).mean().to_numpy()
    avg_volume_20d_roll = volume_series.rolling(20, min_periods=1).mean().to_numpy()
    avg_dollar_volume_20d_roll = (close_series * volume_series).rolling(20, min_periods=1).mean().to_numpy()

    break_indices = np.arange(consolidation_days, len(data) - 1 - max_horizon)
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
    reentry_is_large_bullish = (
        (close[break_indices + 1] > open_prices[break_indices + 1])
        & (body_ratio[break_indices + 1] >= min_reentry_body_ratio)
    )
    gap_up = open_prices[break_indices + 1] > close[break_indices] * (1 + reentry_buffer)
    engulfed_break_body = close[break_indices + 1] >= open_prices[break_indices] * (1 + reentry_buffer)
    reentry_not_far_above = close[break_indices + 1] <= box_high_values * 1.04
    gap_open_not_far_above = open_prices[break_indices + 1] <= box_high_values * 1.04
    returned_to_box_by_close = (close[break_indices + 1] >= box_low_values * (1 + reentry_buffer)) & reentry_not_far_above
    returned_to_box_by_gap = (
        gap_up
        & (open_prices[break_indices + 1] >= box_low_values * (1 + reentry_buffer))
        & gap_open_not_far_above
    )
    returned_to_box = returned_to_box_by_close | returned_to_box_by_gap
    reentered_up = engulfed_break_body & returned_to_box
    valid_indices = break_indices[
        base_mask
        & broke_down
        & break_is_large_bearish
        & closed_down
        & reentry_is_large_bullish
        & reentered_up
        & reentry_not_far_above
    ]

    for break_idx in valid_indices:
        reentry_idx = break_idx + 1
        box_high = float(box_high_roll[break_idx])
        box_low = float(box_low_roll[break_idx])
        box_range_pct = float((box_high - box_low) / close[break_idx - 1])
        break_strength = (box_low - float(low[break_idx])) / box_low
        gap_up_signal = float(open_prices[reentry_idx]) > float(close[break_idx]) * (1 + reentry_buffer)
        engulfed_signal = float(close[reentry_idx]) >= float(open_prices[break_idx]) * (1 + reentry_buffer)
        close_not_far_above = float(close[reentry_idx]) <= box_high * 1.04
        open_not_far_above = float(open_prices[reentry_idx]) <= box_high * 1.04
        returned_by_close = float(close[reentry_idx]) >= box_low * (1 + reentry_buffer) and close_not_far_above
        returned_by_gap = (
            gap_up_signal
            and float(open_prices[reentry_idx]) >= box_low * (1 + reentry_buffer)
            and open_not_far_above
        )
        reentry_price = float(close[reentry_idx]) if returned_by_close else float(open_prices[reentry_idx])
        reentry_method = "gap_engulf" if gap_up_signal else "close_engulf"
        reentry_position = (reentry_price - box_low) / max(box_high - box_low, 1e-9)
        score_without_recency = 50 + (max_box_range - box_range_pct) * 140 + break_strength * 500 + reentry_position * 16
        emulated_current_score = score_without_recency + 10.8
        trend_20d = np.nan
        trend_60d = np.nan
        if reentry_idx >= 20 and float(close[reentry_idx - 20]) > 0:
            trend_20d = float(close[reentry_idx] / close[reentry_idx - 20] - 1)
        if reentry_idx >= 60 and float(close[reentry_idx - 60]) > 0:
            trend_60d = float(close[reentry_idx] / close[reentry_idx - 60] - 1)
        avg_volume_20d = float(avg_volume_20d_roll[reentry_idx])
        avg_dollar_volume_20d = float(avg_dollar_volume_20d_roll[reentry_idx])

        row: dict[str, Any] = {
            "symbol": stock.symbol,
            "yahoo_symbol": stock.yahoo_symbol,
            "company": stock.name,
            "market": (stock.exchange or "").strip().upper() or "-",
            "sector": stock.sector,
            "industry": stock.industry,
            "country": stock.country,
            "market_cap_b": stock.market_cap_billion,
            "reentry_index": reentry_idx,
            "signal_date": dates[reentry_idx].date().isoformat(),
            "year": int(dates[reentry_idx].year),
            "box_start": dates[break_idx - consolidation_days].date().isoformat(),
            "box_end": dates[break_idx - 1].date().isoformat(),
            "break_date": dates[break_idx].date().isoformat(),
            "box_low": box_low,
            "box_high": box_high,
            "box_range_pct": box_range_pct,
            "break_open": float(open_prices[break_idx]),
            "break_high": float(high[break_idx]),
            "break_low": float(low[break_idx]),
            "break_close": float(close[break_idx]),
            "break_body_pct": float(body_ratio[break_idx]),
            "break_strength": break_strength,
            "reentry_open": float(open_prices[reentry_idx]),
            "reentry_high": float(high[reentry_idx]),
            "reentry_low": float(low[reentry_idx]),
            "reentry_close": float(close[reentry_idx]),
            "reentry_body_pct": float(body_ratio[reentry_idx]),
            "reentry_price": reentry_price,
            "reentry_method": reentry_method,
            "reentry_gap_up": gap_up_signal,
            "reentry_engulfed_break_body": engulfed_signal,
            "reentry_returned_to_box": returned_by_close or returned_by_gap,
            "reentry_position": reentry_position,
            "score_without_recency": min(100.0, score_without_recency),
            "emulated_current_score": min(100.0, emulated_current_score),
            "trend_20d": trend_20d,
            "trend_60d": trend_60d,
            "avg_volume_20d": avg_volume_20d,
            "avg_dollar_volume_20d": avg_dollar_volume_20d,
            "above_ma200": bool(
                not pd.isna(ma200[reentry_idx])
                and float(close[reentry_idx]) > float(ma200[reentry_idx])
            ),
        }
        rows.append(add_outcomes(row, data, reentry_idx))

    return rows

def add_outcomes(row: dict[str, Any], data: pd.DataFrame, signal_idx: int) -> dict[str, Any]:
    signal_close = float(data["Close"].iloc[signal_idx])
    row["signal_close"] = signal_close

    if signal_idx + 1 < len(data):
        next_open = float(data["Open"].iloc[signal_idx + 1])
        row["next_open"] = next_open
        row["gap_next_open"] = next_open / signal_close - 1 if signal_close > 0 else np.nan
    else:
        row["next_open"] = np.nan
        row["gap_next_open"] = np.nan

    for horizon in HORIZONS:
        exit_idx = signal_idx + horizon
        if exit_idx >= len(data):
            row[f"ret_cc_{horizon}d"] = np.nan
            row[f"ret_entry_{horizon}d"] = np.nan
            row[f"mfe_entry_{horizon}d"] = np.nan
            row[f"mae_entry_{horizon}d"] = np.nan
            continue

        exit_close = float(data["Close"].iloc[exit_idx])
        row[f"close_after_{horizon}d"] = exit_close
        row[f"ret_cc_{horizon}d"] = exit_close / signal_close - 1 if signal_close > 0 else np.nan

        next_open = row.get("next_open", np.nan)
        if next_open and not pd.isna(next_open) and next_open > 0:
            row[f"ret_entry_{horizon}d"] = exit_close / float(next_open) - 1
            future = data.iloc[signal_idx + 1 : signal_idx + horizon + 1]
            row[f"mfe_entry_{horizon}d"] = float(future["High"].max()) / float(next_open) - 1
            row[f"mae_entry_{horizon}d"] = float(future["Low"].min()) / float(next_open) - 1
        else:
            row[f"ret_entry_{horizon}d"] = np.nan
            row[f"mfe_entry_{horizon}d"] = np.nan
            row[f"mae_entry_{horizon}d"] = np.nan

    row["ret_cc_2d_daily_only"] = (
        float(data["Close"].iloc[signal_idx + 2]) / float(data["Close"].iloc[signal_idx + 1]) - 1
        if signal_idx + 2 < len(data) and float(data["Close"].iloc[signal_idx + 1]) > 0
        else np.nan
    )
    return row


def apply_nonoverlap(events: pd.DataFrame, min_gap_days: int) -> pd.DataFrame:
    if events.empty or min_gap_days <= 0:
        return events.copy()

    keep_indices: list[int] = []
    for _, group in events.sort_values(["symbol", "reentry_index"]).groupby("symbol", sort=False):
        last_kept = -10**9
        for idx, row in group.iterrows():
            current = int(row["reentry_index"])
            if current - last_kept > min_gap_days:
                keep_indices.append(idx)
                last_kept = current

    return events.loc[keep_indices].sort_values(["signal_date", "symbol"]).reset_index(drop=True)


def build_baseline_rows(
    histories: dict[str, pd.DataFrame],
    stock_by_yahoo: dict[str, StockInfo],
    signal_pairs: set[tuple[str, int]],
    min_start_index: int,
    max_horizon: int = max(HORIZONS),
    sample_per_symbol: int | None = None,
    seed: int = 42,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    rng = np.random.default_rng(seed)
    for yahoo_symbol, frame in histories.items():
        data = _clean_frame(frame)
        stock = stock_by_yahoo.get(yahoo_symbol)
        if stock is None or data.empty or len(data) <= min_start_index + max_horizon + 1:
            continue
        dates = list(pd.to_datetime(data.index))
        indices = np.arange(min_start_index, len(data) - max_horizon)
        if sample_per_symbol and sample_per_symbol > 0 and len(indices) > sample_per_symbol:
            indices = np.sort(rng.choice(indices, size=sample_per_symbol, replace=False))
        for signal_idx in indices:
            signal_idx = int(signal_idx)
            is_signal = (stock.symbol, signal_idx) in signal_pairs
            row = {
                "symbol": stock.symbol,
                "signal_date": dates[signal_idx].date().isoformat(),
                "year": int(dates[signal_idx].year),
                "market": (stock.exchange or "").strip().upper() or "-",
                "sector": stock.sector,
                "is_signal_day": is_signal,
            }
            rows.append(add_outcomes(row, data, signal_idx))
    return pd.DataFrame(rows)


def wilson_ci(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total <= 0:
        return (np.nan, np.nan)
    p = successes / total
    denom = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / denom
    half = z * math.sqrt((p * (1 - p) + z**2 / (4 * total)) / total) / denom
    return (center - half, center + half)


def bootstrap_mean_ci(values: pd.Series, iterations: int = 2000, seed: int = 42) -> tuple[float, float]:
    clean = values.dropna().to_numpy(dtype=float)
    if len(clean) == 0:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    means = np.empty(iterations)
    for index in range(iterations):
        sample = rng.choice(clean, size=len(clean), replace=True)
        means[index] = sample.mean()
    return (float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5)))


def summarize_returns(frame: pd.DataFrame, label: str, return_columns: list[str]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for column in return_columns:
        values = pd.to_numeric(frame[column], errors="coerce").dropna() if column in frame else pd.Series(dtype=float)
        wins = int((values > 0).sum())
        total = int(values.count())
        win_low, win_high = wilson_ci(wins, total)
        mean_low, mean_high = bootstrap_mean_ci(values)
        losses = values[values < 0]
        gains = values[values > 0]
        rows.append(
            {
                "sample": label,
                "metric": column,
                "n": total,
                "win_rate": wins / total if total else np.nan,
                "win_rate_ci_low": win_low,
                "win_rate_ci_high": win_high,
                "avg_return": float(values.mean()) if total else np.nan,
                "avg_return_ci_low": mean_low,
                "avg_return_ci_high": mean_high,
                "median_return": float(values.median()) if total else np.nan,
                "std_return": float(values.std(ddof=1)) if total > 1 else np.nan,
                "avg_win": float(gains.mean()) if len(gains) else np.nan,
                "avg_loss": float(losses.mean()) if len(losses) else np.nan,
                "profit_factor": float(gains.sum() / abs(losses.sum())) if abs(losses.sum()) > 0 else np.nan,
                "p05": float(values.quantile(0.05)) if total else np.nan,
                "p25": float(values.quantile(0.25)) if total else np.nan,
                "p75": float(values.quantile(0.75)) if total else np.nan,
                "p95": float(values.quantile(0.95)) if total else np.nan,
            }
        )
    return pd.DataFrame(rows)


def summarize_by_group(frame: pd.DataFrame, group_column: str, metric: str, min_n: int = 8) -> pd.DataFrame:
    if frame.empty or group_column not in frame or metric not in frame:
        return pd.DataFrame()
    rows: list[dict[str, Any]] = []
    for group, part in frame.groupby(group_column, dropna=False):
        values = pd.to_numeric(part[metric], errors="coerce").dropna()
        if len(values) < min_n:
            continue
        rows.append(
            {
                "group_type": group_column,
                "group": str(group),
                "n": int(len(values)),
                "win_rate": float((values > 0).mean()),
                "avg_return": float(values.mean()),
                "median_return": float(values.median()),
                "p25": float(values.quantile(0.25)),
                "p75": float(values.quantile(0.75)),
            }
        )
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values(["group_type", "avg_return"], ascending=[True, False])


def summarize_entry_risk(frame: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for horizon in HORIZONS:
        mfe = pd.to_numeric(frame.get(f"mfe_entry_{horizon}d", pd.Series(dtype=float)), errors="coerce").dropna()
        mae = pd.to_numeric(frame.get(f"mae_entry_{horizon}d", pd.Series(dtype=float)), errors="coerce").dropna()
        rows.append(
            {
                "horizon": f"{horizon}d",
                "n": int(min(len(mfe), len(mae))),
                "avg_mfe": float(mfe.mean()) if len(mfe) else np.nan,
                "median_mfe": float(mfe.median()) if len(mfe) else np.nan,
                "p75_mfe": float(mfe.quantile(0.75)) if len(mfe) else np.nan,
                "avg_mae": float(mae.mean()) if len(mae) else np.nan,
                "median_mae": float(mae.median()) if len(mae) else np.nan,
                "p25_mae": float(mae.quantile(0.25)) if len(mae) else np.nan,
                "pct_mfe_ge_1pct": float((mfe >= 0.01).mean()) if len(mfe) else np.nan,
                "pct_mfe_ge_2pct": float((mfe >= 0.02).mean()) if len(mfe) else np.nan,
                "pct_mae_le_minus_1pct": float((mae <= -0.01).mean()) if len(mae) else np.nan,
                "pct_mae_le_minus_2pct": float((mae <= -0.02).mean()) if len(mae) else np.nan,
            }
        )
    return pd.DataFrame(rows)


def add_buckets(events: pd.DataFrame) -> pd.DataFrame:
    if events.empty:
        return events

    output = events.copy()
    output["ma200_state"] = np.where(output["above_ma200"], "above MA200", "below/unknown MA200")
    output["market_cap_bucket"] = pd.cut(
        pd.to_numeric(output.get("market_cap_b", pd.Series(dtype=float)), errors="coerce"),
        bins=[-np.inf, 0.3, 2, 10, 50, 200, np.inf],
        labels=["< $0.3B", "$0.3-2B", "$2-10B", "$10-50B", "$50-200B", "> $200B"],
    ).astype(str)
    output["liquidity_bucket"] = pd.cut(
        pd.to_numeric(output.get("avg_dollar_volume_20d", pd.Series(dtype=float)), errors="coerce"),
        bins=[-np.inf, 5_000_000, 20_000_000, 100_000_000, np.inf],
        labels=["< $5M/day", "$5-20M/day", "$20-100M/day", "> $100M/day"],
    ).astype(str)
    output["price_bucket"] = pd.cut(
        pd.to_numeric(output.get("signal_close", pd.Series(dtype=float)), errors="coerce"),
        bins=[-np.inf, 2, 5, 20, 100, np.inf],
        labels=["< $2", "$2-5", "$5-20", "$20-100", "> $100"],
    ).astype(str)
    output["box_range_bucket"] = pd.cut(
        output["box_range_pct"],
        bins=[-np.inf, 0.035, 0.055, np.inf],
        labels=["tight <=3.5%", "mid 3.5-5.5%", "wide >5.5%"],
    ).astype(str)
    output["break_strength_bucket"] = pd.cut(
        output["break_strength"],
        bins=[-np.inf, 0.015, 0.035, np.inf],
        labels=["shallow <=1.5%", "normal 1.5-3.5%", "deep >3.5%"],
    ).astype(str)
    if output["emulated_current_score"].nunique(dropna=True) >= 4:
        output["score_bucket"] = pd.qcut(
            output["emulated_current_score"],
            q=4,
            duplicates="drop",
        ).astype(str)
    else:
        output["score_bucket"] = "all"
    return output


def write_outputs(
    output_dir: Path,
    universe: list[StockInfo],
    histories: dict[str, pd.DataFrame],
    raw_events: pd.DataFrame,
    events: pd.DataFrame,
    baseline: pd.DataFrame,
    settings: BacktestSettings,
    config: dict[str, Any],
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "universe": output_dir / "universe.csv",
        "coverage": output_dir / "coverage.csv",
        "events_raw": output_dir / "events_raw.csv",
        "events": output_dir / "events_nonoverlap.csv",
        "summary": output_dir / "summary.csv",
        "group_summary": output_dir / "group_summary.csv",
        "risk_summary": output_dir / "risk_summary.csv",
        "baseline_summary": output_dir / "baseline_summary.csv",
        "report_payload": output_dir / "report_payload.json",
    }

    universe_frame = pd.DataFrame(asdict(stock) for stock in universe)
    universe_frame.to_csv(paths["universe"], index=False, encoding="utf-8-sig")

    coverage_rows = []
    for stock in universe:
        frame = histories.get(stock.yahoo_symbol, pd.DataFrame())
        clean = _clean_frame(frame)
        coverage_rows.append(
            {
                "symbol": stock.symbol,
                "yahoo_symbol": stock.yahoo_symbol,
                "company": stock.name,
                "market": (stock.exchange or "").strip().upper() or "-",
                "sector": stock.sector,
                "rows": len(clean),
                "start_date": clean.index.min().date().isoformat() if not clean.empty else None,
                "end_date": clean.index.max().date().isoformat() if not clean.empty else None,
            }
        )
    coverage = pd.DataFrame(coverage_rows)
    coverage.to_csv(paths["coverage"], index=False, encoding="utf-8-sig")
    raw_events.to_csv(paths["events_raw"], index=False, encoding="utf-8-sig")
    events.to_csv(paths["events"], index=False, encoding="utf-8-sig")

    return_columns = (
        [f"ret_cc_{horizon}d" for horizon in HORIZONS]
        + [f"ret_entry_{horizon}d" for horizon in HORIZONS]
        + [f"ret_entry_{horizon}d_net" for horizon in HORIZONS if f"ret_entry_{horizon}d_net" in events.columns]
    )
    summary = summarize_returns(events, "2B non-overlap signals", return_columns)
    if not baseline.empty:
        baseline_non_signal = baseline[~baseline["is_signal_day"]].copy()
        baseline_summary = summarize_returns(baseline_non_signal, "non-signal eligible days", return_columns)
    else:
        baseline_summary = pd.DataFrame()

    summary.to_csv(paths["summary"], index=False, encoding="utf-8-sig")
    baseline_summary.to_csv(paths["baseline_summary"], index=False, encoding="utf-8-sig")
    risk_summary = summarize_entry_risk(events)
    risk_summary.to_csv(paths["risk_summary"], index=False, encoding="utf-8-sig")

    grouped = []
    event_groups = [
        "year",
        "market",
        "sector",
        "ma200_state",
        "market_cap_bucket",
        "liquidity_bucket",
        "price_bucket",
        "box_range_bucket",
        "break_strength_bucket",
        "score_bucket",
    ]
    for group_column in event_groups:
        grouped.append(summarize_by_group(events, group_column, "ret_entry_2d", min_n=6))
    group_summary = pd.concat([part for part in grouped if not part.empty], ignore_index=True) if grouped else pd.DataFrame()
    group_summary.to_csv(paths["group_summary"], index=False, encoding="utf-8-sig")

    latest_bar_dates = [
        pd.to_datetime(frame.index.max()).date().isoformat()
        for frame in histories.values()
        if frame is not None and not frame.empty
    ]
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "settings": asdict(settings),
        "config_extract": {
            "universe": config.get("universe", {}),
            "data": {**config.get("data", {}), "period_used_for_backtest": settings.period},
            "patterns": config.get("patterns", {}),
        },
        "coverage": {
            "universe_count": len(universe),
            "symbols_with_history": int((coverage["rows"] > 0).sum()) if not coverage.empty else 0,
            "raw_event_count": int(len(raw_events)),
            "nonoverlap_event_count": int(len(events)),
            "baseline_eligible_non_signal_days": int((~baseline["is_signal_day"]).sum()) if not baseline.empty else 0,
            "baseline_sample_per_symbol": settings.baseline_sample_per_symbol,
            "earliest_history": coverage["start_date"].dropna().min() if not coverage.empty else None,
            "latest_history": max(latest_bar_dates) if latest_bar_dates else None,
        },
        "summary": summary.to_dict(orient="records"),
        "baseline_summary": baseline_summary.to_dict(orient="records"),
        "risk_summary": risk_summary.to_dict(orient="records"),
        "group_summary": group_summary.to_dict(orient="records"),
        "top_recent_events": events.sort_values("signal_date", ascending=False).head(25).to_dict(orient="records"),
        "paths": {key: str(path.resolve()) for key, path in paths.items()},
    }
    paths["report_payload"].write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )
    return paths


def run_backtest(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    settings = BacktestSettings(
        period=args.period,
        min_gap_days=args.min_gap_days,
        round_trip_cost_bps=args.round_trip_cost_bps,
        max_symbols=args.max_symbols,
        provider=args.provider or str(deep_get(config, "data.provider", "nasdaq")),
        min_market_cap=(
            float(args.min_market_cap)
            if args.min_market_cap is not None
            else float(deep_get(config, "universe.min_market_cap", 100_000_000_000))
        ),
        include_china_related=bool(args.include_china_related),
        baseline_sample_per_symbol=(
            int(args.baseline_sample_per_symbol)
            if args.baseline_sample_per_symbol and args.baseline_sample_per_symbol > 0
            else None
        ),
        batch_size=(
            int(args.batch_size)
            if args.batch_size is not None
            else int(deep_get(config, "data.batch_size", 60))
        ),
        workers=(
            int(args.workers)
            if args.workers is not None
            else int(deep_get(config, "data.nasdaq_workers", 4))
        ),
    )
    output_dir = Path(args.output_dir)
    max_symbols = settings.max_symbols if settings.max_symbols is not None else deep_get(config, "universe.max_symbols", None)
    if max_symbols is not None and int(max_symbols) <= 0:
        max_symbols = None
    exclude_countries = [] if settings.include_china_related else list(deep_get(config, "universe.exclude_countries", []))
    china_keywords = [] if settings.include_china_related else list(deep_get(config, "universe.china_name_keywords", []))

    universe = build_universe(
        min_market_cap=settings.min_market_cap,
        max_symbols=max_symbols,
        exclude_countries=exclude_countries,
        china_name_keywords=china_keywords,
        timeout=int(deep_get(config, "data.request_timeout_seconds", 30)),
    )
    symbols = [stock.yahoo_symbol for stock in universe]
    cache_dir = output_dir / "cache"
    histories = fetch_histories_with_cache(
        symbols,
        config=config,
        settings=settings,
        cache_dir=cache_dir,
        refresh_cache=args.refresh_cache,
    )

    params = dict(deep_get(config, "patterns", {}))
    event_rows: list[dict[str, Any]] = []
    stock_by_yahoo = {stock.yahoo_symbol: stock for stock in universe}
    for stock in universe:
        frame = histories.get(stock.yahoo_symbol, pd.DataFrame())
        event_rows.extend(detect_two_b_bottom_events(frame, stock, params))

    raw_events = pd.DataFrame(event_rows).sort_values(["signal_date", "symbol"]).reset_index(drop=True)
    raw_events = add_buckets(raw_events)
    events = apply_nonoverlap(raw_events, settings.min_gap_days)
    events = add_buckets(events)

    signal_pairs = set(zip(raw_events.get("symbol", pd.Series(dtype=str)), raw_events.get("reentry_index", pd.Series(dtype=int))))
    min_start_index = int(params.get("two_b", {}).get("consolidation_days", 8)) + 1
    baseline = build_baseline_rows(
        histories=histories,
        stock_by_yahoo=stock_by_yahoo,
        signal_pairs=signal_pairs,
        min_start_index=min_start_index,
        sample_per_symbol=settings.baseline_sample_per_symbol,
    )

    # Round-trip cost is applied to next-open entry returns for trading interpretation.
    cost = settings.round_trip_cost_bps / 10_000
    for frame in [raw_events, events, baseline]:
        if frame.empty:
            continue
        for horizon in HORIZONS:
            column = f"ret_entry_{horizon}d"
            if column in frame:
                frame[f"{column}_net"] = frame[column] - cost

    paths = write_outputs(output_dir, universe, histories, raw_events, events, baseline, settings, config)
    return {
        "settings": asdict(settings),
        "universe": len(universe),
        "histories": len(histories),
        "raw_events": len(raw_events),
        "events": len(events),
        "paths": {key: str(path) for key, path in paths.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest current 2B bottom false-breakout rule on historical daily bars.")
    parser.add_argument("--config", default="config.yaml", help="Path to config YAML.")
    parser.add_argument("--period", default="10y", help="Historical period to fetch, e.g. 2y, 5y, 10y.")
    parser.add_argument("--provider", default=None, help="Data provider override; defaults to config data.provider.")
    parser.add_argument("--max-symbols", type=int, default=None, help="Override universe.max_symbols; use 0 for no cap.")
    parser.add_argument("--min-market-cap", type=float, default=None, help="Override universe.min_market_cap; use 0 for no cap.")
    parser.add_argument(
        "--include-china-related",
        action="store_true",
        help="Do not apply the config China/Hong Kong/Macau exclusion filters.",
    )
    parser.add_argument(
        "--baseline-sample-per-symbol",
        type=int,
        default=0,
        help="Sample this many eligible non-signal/eligible days per symbol for baseline; 0 keeps all days.",
    )
    parser.add_argument("--batch-size", type=int, default=None, help="Override data.batch_size for fetching.")
    parser.add_argument("--workers", type=int, default=None, help="Override data.nasdaq_workers for NASDAQ fetching.")
    parser.add_argument("--min-gap-days", type=int, default=3, help="Minimum gap between kept signals on the same symbol.")
    parser.add_argument("--round-trip-cost-bps", type=float, default=10.0, help="Round-trip trading cost in basis points.")
    parser.add_argument("--output-dir", default="output/two_b_backtest", help="Output directory.")
    parser.add_argument("--refresh-cache", action="store_true", help="Ignore cached historical CSV files.")
    args = parser.parse_args()

    result = run_backtest(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
