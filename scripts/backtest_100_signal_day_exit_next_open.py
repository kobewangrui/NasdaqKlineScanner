from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


PATTERN_TWO_B_BOTTOM = "2B底部假突破"
PATTERN_LOWER_SHADOW = "连续下影线"
DEFAULT_INITIAL_CAPITAL_WAN = 10_000.0


def _parse_int_list(text: str) -> list[int]:
    values: list[int] = []
    for item in str(text).split(","):
        item = item.strip()
        if not item:
            continue
        value = int(item)
        if value > 0 and value not in values:
            values.append(value)
    return values


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if pd.isna(value):
        return None
    raise TypeError(f"Object of type {type(value)!r} is not JSON serializable")


def _read_price_frame(path: str | Path) -> pd.DataFrame:
    frame = pd.read_csv(path, parse_dates=["Date"])
    frame = frame.sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True)
    for column in ["Open", "High", "Low", "Close", "Volume"]:
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame.dropna(subset=["Open", "Close"]).reset_index(drop=True)


def _format_wan(value: float) -> str:
    return f"{value:,.2f}万元"


def _format_pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def build_trades(
    events: pd.DataFrame,
    trade_count: int,
    initial_capital_wan: float,
    exit_hold_days: list[int],
) -> pd.DataFrame:
    trades: list[dict[str, Any]] = []
    frames: dict[str, pd.DataFrame] = {}

    for pattern, pattern_events in events.groupby("pattern", sort=False):
        capital_by_hold = {hold: float(initial_capital_wan) for hold in exit_hold_days}
        accepted_by_hold = {hold: 0 for hold in exit_hold_days}
        ordered = pattern_events.sort_values(["signal_date", "symbol", "signal_index"]).reset_index(drop=True)
        for _, event in ordered.iterrows():
            if all(accepted_by_hold[hold] >= trade_count for hold in exit_hold_days):
                break

            source_file = str(event.get("source_file", ""))
            if not source_file:
                continue
            if source_file not in frames:
                try:
                    frames[source_file] = _read_price_frame(source_file)
                except Exception:
                    frames[source_file] = pd.DataFrame()
            frame = frames[source_file]
            if frame.empty:
                continue

            signal_idx = int(event["signal_index"])
            if signal_idx < 0 or signal_idx >= len(frame):
                continue

            buy_close = float(frame.loc[signal_idx, "Close"])
            if buy_close <= 0:
                continue

            for hold in exit_hold_days:
                if accepted_by_hold[hold] >= trade_count:
                    continue
                exit_idx = signal_idx + hold
                if exit_idx >= len(frame):
                    continue
                sell_close = float(frame.loc[exit_idx, "Close"])
                if sell_close <= 0:
                    continue

                start_capital = capital_by_hold[hold]
                shares = start_capital / buy_close
                pnl = shares * (sell_close - buy_close)
                ret = sell_close / buy_close - 1
                capital_by_hold[hold] = start_capital + pnl
                accepted_by_hold[hold] += 1

                trades.append(
                    {
                        "pattern": pattern,
                        "exit_hold_days": hold,
                        "trade_no": accepted_by_hold[hold],
                        "symbol": event["symbol"],
                        "company": event.get("company", ""),
                        "market": event.get("market", ""),
                        "signal_date": pd.to_datetime(frame.loc[signal_idx, "Date"]).date().isoformat(),
                        "buy_date": pd.to_datetime(frame.loc[signal_idx, "Date"]).date().isoformat(),
                        "buy_price_close": buy_close,
                        "sell_date": pd.to_datetime(frame.loc[exit_idx, "Date"]).date().isoformat(),
                        "sell_price_close": sell_close,
                        "return_pct": ret,
                        "win": bool(ret > 0),
                        "start_capital_wan": start_capital,
                        "shares_wan_units": shares,
                        "pnl_wan": pnl,
                        "end_capital_wan": capital_by_hold[hold],
                        "source_file": source_file,
                    }
                )

    return pd.DataFrame(trades)


def summarize_trades(trades: pd.DataFrame, initial_capital_wan: float, trade_count: int) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    if trades.empty:
        return pd.DataFrame()

    for (pattern, hold), group in trades.groupby(["pattern", "exit_hold_days"], sort=False):
        ordered = group.sort_values("trade_no")
        returns = pd.to_numeric(ordered["return_pct"], errors="coerce").dropna()
        wins = returns > 0
        final_capital = float(ordered["end_capital_wan"].iloc[-1])
        peak = ordered["end_capital_wan"].cummax()
        drawdown = ordered["end_capital_wan"] / peak - 1
        rows.append(
            {
                "pattern": pattern,
                "exit_hold_days": int(hold),
                "requested_trades": trade_count,
                "actual_trades": int(len(ordered)),
                "initial_capital_wan": initial_capital_wan,
                "final_capital_wan": final_capital,
                "total_pnl_wan": final_capital - initial_capital_wan,
                "cumulative_return": final_capital / initial_capital_wan - 1,
                "win_rate": float(wins.mean()) if len(wins) else np.nan,
                "avg_return_per_trade": float(returns.mean()) if len(returns) else np.nan,
                "median_return_per_trade": float(returns.median()) if len(returns) else np.nan,
                "best_trade_return": float(returns.max()) if len(returns) else np.nan,
                "worst_trade_return": float(returns.min()) if len(returns) else np.nan,
                "max_drawdown": float(drawdown.min()) if len(drawdown) else np.nan,
                "first_trade_date": ordered["buy_date"].iloc[0],
                "last_trade_date": ordered["sell_date"].iloc[-1],
            }
        )
    return pd.DataFrame(rows).sort_values(["pattern", "exit_hold_days"]).reset_index(drop=True)


def best_exit_table(summary: pd.DataFrame) -> pd.DataFrame:
    if summary.empty:
        return pd.DataFrame()
    idx = summary.groupby("pattern")["cumulative_return"].idxmax()
    return summary.loc[idx].sort_values("pattern").reset_index(drop=True)


def write_report(
    output_dir: Path,
    trades: pd.DataFrame,
    summary: pd.DataFrame,
    best_exits: pd.DataFrame,
    settings: dict[str, Any],
) -> Path:
    lines = [
        "# 100笔交易五日卖出回测报告",
        "",
        f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 测试口径",
        "",
        f"- 每个策略取最早可完整成交的 `{settings['trade_count']}` 笔交易。",
        "- 买入：信号出现当天按收盘价买入。",
        f"- 卖出：分别按信号后第 `{','.join(map(str, settings['exit_hold_days']))}` 个交易日收盘价卖出，不判断涨跌。",
        f"- 初始本金：`{_format_wan(settings['initial_capital_wan'])}`，每个策略的每个卖出日分别独立滚动复利。",
        "- 未计入佣金、滑点、税费、真实可成交量限制。",
        "",
        "## 最优卖出日",
        "",
        "| 策略 | 最优卖出日 | 实测笔数 | 结束本金 | 盈亏 | 累计收益 | 胜率 | 单笔平均 | 最大回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for _, row in best_exits.iterrows():
        lines.append(
            "| {pattern} | D+{hold}收盘 | {n} | {final} | {pnl} | {cum} | {win} | {avg} | {dd} |".format(
                pattern=row["pattern"],
                hold=int(row["exit_hold_days"]),
                n=int(row["actual_trades"]),
                final=_format_wan(float(row["final_capital_wan"])),
                pnl=_format_wan(float(row["total_pnl_wan"])),
                cum=_format_pct(float(row["cumulative_return"])),
                win=_format_pct(float(row["win_rate"])),
                avg=_format_pct(float(row["avg_return_per_trade"])),
                dd=_format_pct(float(row["max_drawdown"])),
            )
        )

    lines.extend(
        [
            "",
            "## 全部结果",
            "",
            "| 策略 | 卖出日 | 实测笔数 | 测试区间 | 初始本金 | 结束本金 | 盈亏 | 累计收益 | 胜率 | 单笔平均 | 单笔中位数 | 最大回撤 | 最好单笔 | 最差单笔 |",
            "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for _, row in summary.iterrows():
        lines.append(
            "| {pattern} | D+{hold}收盘 | {n} | {start} 至 {end} | {initial} | {final} | {pnl} | {cum} | {win} | {avg} | {median} | {dd} | {best} | {worst} |".format(
                pattern=row["pattern"],
                hold=int(row["exit_hold_days"]),
                n=int(row["actual_trades"]),
                start=row["first_trade_date"],
                end=row["last_trade_date"],
                initial=_format_wan(float(row["initial_capital_wan"])),
                final=_format_wan(float(row["final_capital_wan"])),
                pnl=_format_wan(float(row["total_pnl_wan"])),
                cum=_format_pct(float(row["cumulative_return"])),
                win=_format_pct(float(row["win_rate"])),
                avg=_format_pct(float(row["avg_return_per_trade"])),
                median=_format_pct(float(row["median_return_per_trade"])),
                dd=_format_pct(float(row["max_drawdown"])),
                best=_format_pct(float(row["best_trade_return"])),
                worst=_format_pct(float(row["worst_trade_return"])),
            )
        )

    lines.extend(
        [
            "",
            "## 交易样例",
            "",
            "完整逐笔结果见 `trades.csv`。下表展示每个策略、每个卖出日的前 3 笔。",
            "",
            "| 策略 | 卖出日 | 序号 | 股票 | 买入日 | 买入收盘 | 卖出日 | 卖出收盘 | 单笔收益 | 期末本金 |",
            "|---|---:|---:|---|---|---:|---|---:|---:|---:|",
        ]
    )
    sample = trades.sort_values(["pattern", "exit_hold_days", "trade_no"]).groupby(
        ["pattern", "exit_hold_days"], sort=False
    ).head(3)
    for _, row in sample.iterrows():
        lines.append(
            "| {pattern} | D+{hold} | {no} | {symbol} | {buy_date} | {buy:.4f} | {sell_date} | {sell:.4f} | {ret} | {capital} |".format(
                pattern=row["pattern"],
                hold=int(row["exit_hold_days"]),
                no=int(row["trade_no"]),
                symbol=row["symbol"],
                buy_date=row["buy_date"],
                buy=float(row["buy_price_close"]),
                sell_date=row["sell_date"],
                sell=float(row["sell_price_close"]),
                ret=_format_pct(float(row["return_pct"])),
                capital=_format_wan(float(row["end_capital_wan"])),
            )
        )

    path = output_dir / "trade_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run(args: argparse.Namespace) -> dict[str, Any]:
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    exit_hold_days = _parse_int_list(args.exit_hold_days)
    if not exit_hold_days:
        raise RuntimeError("No valid exit hold days were provided.")

    events = pd.read_csv(args.events_csv, low_memory=False)
    events = events[events["pattern"].isin([PATTERN_TWO_B_BOTTOM, PATTERN_LOWER_SHADOW])].copy()
    if events.empty:
        raise RuntimeError("No 2B bottom or lower-shadow events found.")

    trades = build_trades(events, args.trade_count, args.initial_capital_wan, exit_hold_days)
    summary = summarize_trades(trades, args.initial_capital_wan, args.trade_count)
    if summary.empty:
        raise RuntimeError("No complete trades could be built from the event file.")
    best_exits = best_exit_table(summary)

    trades_path = output_dir / "trades.csv"
    summary_path = output_dir / "summary.csv"
    best_path = output_dir / "best_exits.csv"
    payload_path = output_dir / "report_payload.json"
    trades.to_csv(trades_path, index=False, encoding="utf-8-sig")
    summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
    best_exits.to_csv(best_path, index=False, encoding="utf-8-sig")
    report_path = write_report(
        output_dir,
        trades,
        summary,
        best_exits,
        {
            "trade_count": args.trade_count,
            "initial_capital_wan": args.initial_capital_wan,
            "exit_hold_days": exit_hold_days,
        },
    )

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "settings": {
            "events_csv": str(Path(args.events_csv).resolve()),
            "trade_count": args.trade_count,
            "initial_capital_wan": args.initial_capital_wan,
            "exit_hold_days": exit_hold_days,
            "buy_rule": "signal day close",
            "sell_rule": "D+N trading day close",
            "fees_slippage": "excluded",
        },
        "paths": {
            "trades": str(trades_path.resolve()),
            "summary": str(summary_path.resolve()),
            "best_exits": str(best_path.resolve()),
            "report": str(report_path.resolve()),
        },
        "summary": summary.to_dict(orient="records"),
        "best_exits": best_exits.to_dict(orient="records"),
    }
    payload_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest first 100 signal-day close to D+N close trades.")
    parser.add_argument("--events-csv", default="output/pattern_outcome_report/case_sources.csv")
    parser.add_argument("--output-dir", default="output/trade_100_signal_day_next_open")
    parser.add_argument("--trade-count", type=int, default=100)
    parser.add_argument("--initial-capital-wan", type=float, default=DEFAULT_INITIAL_CAPITAL_WAN)
    parser.add_argument("--exit-hold-days", default="1,2,3,4,5")
    args = parser.parse_args()
    result = run(args)
    print(json.dumps(result["best_exits"], ensure_ascii=False, indent=2, default=_json_default))


if __name__ == "__main__":
    main()
