from __future__ import annotations

import argparse
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from .config import deep_get, load_config
from .data_sources import StockInfo, build_universe, fetch_ohlcv_batch
from .patterns import PatternSignal, normalize_enabled_patterns, scan_patterns


def scan_universe(
    config: dict[str, Any],
    max_symbols: int | None = None,
    enabled_patterns: set[str] | None = None,
) -> tuple[list[StockInfo], dict[str, pd.DataFrame], list[PatternSignal]]:
    if enabled_patterns is None:
        enabled_patterns = normalize_enabled_patterns(deep_get(config, "patterns.default_enabled", None))

    universe = build_universe(
        min_market_cap=float(deep_get(config, "universe.min_market_cap", 20_000_000_000)),
        max_symbols=max_symbols if max_symbols is not None else deep_get(config, "universe.max_symbols", None),
        exclude_countries=list(deep_get(config, "universe.exclude_countries", [])),
        china_name_keywords=list(deep_get(config, "universe.china_name_keywords", [])),
        timeout=int(deep_get(config, "data.request_timeout_seconds", 30)),
        sources=deep_get(config, "universe.sources", ["nasdaq"]),
        screener_exchanges=list(deep_get(config, "universe.screener_exchanges", ["NASDAQ", "NYSE", "AMEX"])),
    )
    symbols = [stock.yahoo_symbol for stock in universe]
    histories = fetch_ohlcv_batch(
        symbols=symbols,
        period=str(deep_get(config, "data.period", "2y")),
        interval=str(deep_get(config, "data.interval", "1d")),
        batch_size=int(deep_get(config, "data.batch_size", 60)),
        pause_seconds=float(deep_get(config, "data.pause_seconds", 0.75)),
        retries=int(deep_get(config, "data.download_retries", 2)),
        provider=str(deep_get(config, "data.provider", "nasdaq")),
        timeout=int(deep_get(config, "data.request_timeout_seconds", 30)),
        workers=int(deep_get(config, "data.nasdaq_workers", 4)),
    )

    signals: list[PatternSignal] = []
    symbol_lookup = {stock.yahoo_symbol: stock.symbol for stock in universe}
    data_provider = str(deep_get(config, "data.provider", "nasdaq"))
    kline_interval = str(deep_get(config, "data.interval", "1d"))
    pattern_params = dict(deep_get(config, "patterns", {}))
    pattern_params["kline_interval"] = kline_interval
    for yahoo_symbol, frame in histories.items():
        display_symbol = symbol_lookup.get(yahoo_symbol, yahoo_symbol)
        stock_signals = scan_patterns(
            frame=frame,
            symbol=display_symbol,
            params=pattern_params,
            enabled_patterns=enabled_patterns,
        )
        for signal in stock_signals:
            signal.details.setdefault("data_provider", data_provider)
            signal.details.setdefault("kline_interval", kline_interval)
        signals.extend(stock_signals)

    signals.sort(key=lambda item: item.score, reverse=True)
    return universe, histories, signals


def signals_to_frame(signals: list[PatternSignal], universe: list[StockInfo]) -> pd.DataFrame:
    stocks = {stock.symbol: stock for stock in universe}
    rows: list[dict[str, Any]] = []
    for signal in signals:
        record = signal.to_record()
        stock = stocks.get(signal.symbol)
        if stock:
            market = (stock.exchange or "").strip().upper() or "-"
            record.update(
                {
                    "company": stock.name,
                    "market": market,
                    "market_cap_b": round(stock.market_cap_billion, 2),
                    "country": stock.country,
                    "sector": stock.sector,
                    "industry": stock.industry,
                    "yahoo_symbol": stock.yahoo_symbol,
                }
            )
        rows.append(record)

    if not rows:
        return pd.DataFrame()
    frame = pd.DataFrame(rows)
    return frame.sort_values(["score", "market_cap_b"], ascending=[False, False])


def summarize_data_freshness(
    histories: dict[str, pd.DataFrame],
    provider: str = "nasdaq",
    max_stale_calendar_days: int = 4,
) -> dict[str, Any]:
    latest_by_symbol = {
        symbol: pd.to_datetime(frame.index[-1]).to_pydatetime()
        for symbol, frame in histories.items()
        if frame is not None and not frame.empty
    }
    if not latest_by_symbol:
        return {
            "provider": provider,
            "latest_bar_date": None,
            "age_days": None,
            "status": "无K线数据",
            "symbols_with_data": 0,
            "lagging_symbols": [],
            "is_stale": True,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    latest_bar_date = max(latest_by_symbol.values())
    now = pd.Timestamp.now().to_pydatetime()
    age_days = (now - latest_bar_date).days
    lagging_symbols = sorted(symbol for symbol, date in latest_by_symbol.items() if date < latest_bar_date)
    is_stale = age_days > max_stale_calendar_days
    status = "最新K线正常" if not is_stale else "最新K线可能滞后"
    if lagging_symbols:
        status += f"，{len(lagging_symbols)}只股票落后于全市场最新日期"

    return {
        "provider": provider,
        "latest_bar_date": pd.Timestamp(latest_bar_date).strftime("%Y-%m-%d %H:%M")
        if latest_bar_date.time() != pd.Timestamp(latest_bar_date.date()).time()
        else latest_bar_date.date().isoformat(),
        "age_days": age_days,
        "status": status,
        "symbols_with_data": len(latest_by_symbol),
        "lagging_symbols": lagging_symbols,
        "is_stale": is_stale,
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def write_signals(output: pd.DataFrame, output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    output.to_csv(path, index=False, encoding="utf-8-sig")
    return path.resolve()


def run_once(config: dict[str, Any], max_symbols: int | None, output_path: str | Path) -> pd.DataFrame:
    started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    universe, histories, signals = scan_universe(config, max_symbols=max_symbols)
    output = signals_to_frame(signals, universe)
    saved_path = write_signals(output, output_path)
    freshness = summarize_data_freshness(
        histories,
        provider=str(deep_get(config, "data.provider", "nasdaq")),
        max_stale_calendar_days=int(deep_get(config, "data.max_stale_calendar_days", 4)),
    )

    print(f"[{started_at}] Universe: {len(universe)}")
    print(f"[{started_at}] Signals: {len(output)}")
    print(
        f"[{started_at}] Data: provider={freshness['provider']} "
        f"latest_bar={freshness['latest_bar_date']} age_days={freshness['age_days']} "
        f"status={freshness['status']}"
    )
    print(f"[{started_at}] Saved: {saved_path}")
    if not output.empty:
        print(
            output[["symbol", "market", "company", "pattern", "status", "score", "market_cap_b"]]
            .head(20)
            .to_string(index=False)
        )
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan US stock daily or 4h K-line patterns.")
    parser.add_argument("--config", default="config.yaml", help="Path to config yaml.")
    parser.add_argument("--max-symbols", type=int, default=None, help="Limit the universe for faster scans.")
    parser.add_argument("--output", default="output/signals.csv", help="CSV output path.")
    parser.add_argument("--watch", action="store_true", help="Keep scanning on a fixed interval.")
    parser.add_argument("--interval", type=int, default=None, help="Watch interval in seconds.")
    parser.add_argument("--data-interval", choices=["1d", "4h"], default=None, help="K-line interval used for pattern scanning.")
    args = parser.parse_args()

    config = load_config(args.config)
    if args.data_interval:
        config.setdefault("data", {})["interval"] = args.data_interval
    interval = args.interval or int(deep_get(config, "monitor.refresh_seconds", 300))
    if args.watch:
        print(f"Watch mode started. Interval: {interval}s. Press Ctrl+C to stop.")
        try:
            while True:
                run_once(config, args.max_symbols, args.output)
                time.sleep(max(10, interval))
        except KeyboardInterrupt:
            print("Watch mode stopped.")
        return

    run_once(config, args.max_symbols, args.output)


if __name__ == "__main__":
    main()
