from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd


# Upper bound for the shadow/body ratio. Body-relative ratios are unbounded
# (a tiny body with a long shadow -> huge ratio), so cap to keep scoring and
# reported metrics finite.
SHADOW_RATIO_CAP = 10.0


PATTERN_HEAD_SHOULDERS_BOTTOM = "头肩底"
PATTERN_HEAD_SHOULDERS_TOP = "头肩顶"
PATTERN_TWO_B_BOTTOM = "2B底部假突破"
PATTERN_TWO_B_BOTTOM_LEGACY = "2B底部假跌破"
PATTERN_TWO_B_TOP = "2B顶部假突破"
PATTERN_FOUR_LOWER_SHADOW = "连续4日下影线>50%"
PATTERN_FOUR_UPPER_SHADOW = "连续4日上影线>50%"
PATTERN_TOP_FRACTAL = "顶分型"
PATTERN_BOTTOM_FRACTAL = "底分型"
PATTERN_FIVE_LOWER_SHADOW_LEGACY = "连续5日下影线>50%"
PATTERN_FIVE_UPPER_SHADOW_LEGACY = "连续5日上影线>50%"
PATTERN_OPTIONS = [
    PATTERN_TOP_FRACTAL,
    PATTERN_BOTTOM_FRACTAL,
    PATTERN_HEAD_SHOULDERS_BOTTOM,
    PATTERN_HEAD_SHOULDERS_TOP,
    PATTERN_TWO_B_BOTTOM,
    PATTERN_TWO_B_TOP,
    PATTERN_FOUR_LOWER_SHADOW,
    PATTERN_FOUR_UPPER_SHADOW,
]
DEFAULT_ENABLED_PATTERNS = {PATTERN_TWO_B_BOTTOM}
PATTERN_ALIASES = {
    PATTERN_TWO_B_BOTTOM_LEGACY: PATTERN_TWO_B_BOTTOM,
    PATTERN_FIVE_LOWER_SHADOW_LEGACY: PATTERN_FOUR_LOWER_SHADOW,
    PATTERN_FIVE_UPPER_SHADOW_LEGACY: PATTERN_FOUR_UPPER_SHADOW,
}


@dataclass(frozen=True)
class Pivot:
    index: int
    date: pd.Timestamp
    kind: str
    price: float


@dataclass
class PatternSignal:
    symbol: str
    pattern: str
    direction: str
    status: str
    score: float
    detected_at: pd.Timestamp
    details: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        record = {
            "symbol": self.symbol,
            "pattern": self.pattern,
            "direction": self.direction,
            "status": self.status,
            "score": round(float(self.score), 1),
            "detected_at": format_signal_timestamp(self.detected_at),
        }
        for key, value in self.details.items():
            if isinstance(value, pd.Timestamp):
                record[key] = format_signal_timestamp(value)
            elif isinstance(value, (np.integer, np.floating)):
                record[key] = float(value)
            else:
                record[key] = value
        return record


def format_signal_timestamp(value: pd.Timestamp) -> str:
    timestamp = pd.to_datetime(value)
    if timestamp.time() == pd.Timestamp(timestamp.date()).time():
        return timestamp.date().isoformat()
    return timestamp.strftime("%Y-%m-%d %H:%M")


def pct_diff(a: float, b: float) -> float:
    base = min(abs(a), abs(b))
    if base == 0:
        return float("inf")
    return abs(a - b) / base


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def candle_body_ratio(open_price: float, high_price: float, low_price: float, close_price: float) -> float:
    candle_range = high_price - low_price
    if candle_range <= 0:
        return 0.0
    return abs(close_price - open_price) / candle_range


def find_pivots(frame: pd.DataFrame, window: int = 3) -> list[Pivot]:
    if len(frame) < window * 2 + 3:
        return []

    highs = frame["High"].to_numpy(dtype=float)
    lows = frame["Low"].to_numpy(dtype=float)
    dates = list(pd.to_datetime(frame.index))
    raw: list[Pivot] = []

    for index in range(window, len(frame) - window):
        high_slice = highs[index - window : index + window + 1]
        low_slice = lows[index - window : index + window + 1]

        if lows[index] <= np.nanmin(low_slice):
            if lows[index] < np.nanmin(np.r_[lows[index - window : index], lows[index + 1 : index + window + 1]]):
                raw.append(Pivot(index=index, date=dates[index], kind="low", price=float(lows[index])))

        if highs[index] >= np.nanmax(high_slice):
            if highs[index] > np.nanmax(np.r_[highs[index - window : index], highs[index + 1 : index + window + 1]]):
                raw.append(Pivot(index=index, date=dates[index], kind="high", price=float(highs[index])))

    raw.sort(key=lambda pivot: (pivot.index, 0 if pivot.kind == "low" else 1))
    return _compress_pivots(raw)


def _compress_pivots(pivots: list[Pivot]) -> list[Pivot]:
    compressed: list[Pivot] = []
    for pivot in pivots:
        if not compressed or compressed[-1].kind != pivot.kind:
            compressed.append(pivot)
            continue

        previous = compressed[-1]
        replace = pivot.price < previous.price if pivot.kind == "low" else pivot.price > previous.price
        if replace:
            compressed[-1] = pivot
    return compressed


def _recent(frame: pd.DataFrame, lookback_days: int) -> pd.DataFrame:
    recent = frame.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if lookback_days:
        recent = recent.tail(lookback_days)
    return recent


def _bars_per_trading_day(params: dict[str, Any]) -> int:
    interval = str(params.get("kline_interval", "1d")).strip().casefold()
    if interval in {"4h", "4hr", "4hour", "4hours"}:
        return 2
    return 1


def _lookback_bars(params: dict[str, Any]) -> int:
    return int(params.get("lookback_days", 180)) * _bars_per_trading_day(params)


def _confirm_days(params: dict[str, Any]) -> int:
    try:
        days = int(params.get("confirm_days", 3))
    except (TypeError, ValueError):
        days = 3
    return max(1, min(3, days))


def _confirm_bars(params: dict[str, Any]) -> int:
    return _confirm_days(params) * _bars_per_trading_day(params)


def _trading_days_to_bars(value: Any, params: dict[str, Any], default: int) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = default
    return max(1, days * _bars_per_trading_day(params))


def normalize_enabled_patterns(enabled_patterns: Any) -> set[str]:
    if enabled_patterns is None:
        return set(DEFAULT_ENABLED_PATTERNS)

    if isinstance(enabled_patterns, str):
        enabled_patterns = [enabled_patterns]

    normalized = {
        PATTERN_ALIASES.get(str(pattern), str(pattern))
        for pattern in enabled_patterns
    }
    return {pattern for pattern in normalized if pattern in PATTERN_OPTIONS}


def detect_inverse_head_shoulders(frame: pd.DataFrame, symbol: str, params: dict[str, Any]) -> PatternSignal | None:
    recent = _recent(frame, _lookback_bars(params))
    if len(recent) < 80:
        return None

    settings = params.get("inverse_head_shoulders", {})
    pivots = find_pivots(recent, int(params.get("pivot_window", 3)))

    max_shoulder_diff = float(settings.get("max_shoulder_diff_pct", 0.12))
    max_neckline_diff = float(settings.get("max_neckline_diff_pct", 0.12))
    min_head_depth = float(settings.get("min_head_depth_pct", 0.06))
    min_pattern_depth = float(settings.get("min_pattern_depth_pct", 0.10))
    breakout_buffer = float(params.get("breakout_buffer_pct", 0.01))
    confirm_bars = _confirm_bars(params)
    min_rebound = float(params.get("min_rebound_pct", 0.04))

    best: PatternSignal | None = None
    for start in range(0, len(pivots) - 4):
        seq = pivots[start : start + 5]
        if [pivot.kind for pivot in seq] != ["low", "high", "low", "high", "low"]:
            continue

        left_shoulder, neck1, head, neck2, right_shoulder = seq
        shoulder_diff = pct_diff(left_shoulder.price, right_shoulder.price)
        neckline_diff = pct_diff(neck1.price, neck2.price)
        if shoulder_diff > max_shoulder_diff or neckline_diff > max_neckline_diff:
            continue

        shoulder_floor = min(left_shoulder.price, right_shoulder.price)
        if head.price >= shoulder_floor * (1 - min_head_depth):
            continue

        neckline = (neck1.price + neck2.price) / 2
        pattern_depth = (neckline - head.price) / neckline
        if pattern_depth < min_pattern_depth:
            continue

        after_right = recent.iloc[right_shoulder.index + 1 :]
        if after_right.empty:
            continue

        latest_close = float(recent["Close"].iloc[-1])
        breakout_level = neckline * (1 + breakout_buffer)
        breakout_mask = after_right["Close"] >= breakout_level
        breakout_recent = False
        breakout_date: pd.Timestamp | None = None
        if breakout_mask.any():
            first_breakout_date = pd.to_datetime(after_right.index[breakout_mask.argmax()])
            breakout_recent = (len(recent) - recent.index.get_loc(first_breakout_date)) <= confirm_bars
            breakout_date = first_breakout_date

        active = latest_close >= right_shoulder.price * (1 + min_rebound / 2) and latest_close >= neckline * 0.88
        if not breakout_recent and not active:
            continue

        recency_bonus = max(0, 18 - (len(recent) - right_shoulder.index) * 0.35)
        score = 38 + pattern_depth * 170
        score += (max_shoulder_diff - shoulder_diff) * 90
        score += (max_neckline_diff - neckline_diff) * 70
        score += recency_bonus
        status = "突破颈线" if breakout_recent else "右肩反弹中"
        if breakout_recent:
            score += 16

        signal = PatternSignal(
            symbol=symbol,
            pattern=PATTERN_HEAD_SHOULDERS_BOTTOM,
            direction="bullish",
            status=status,
            score=clamp(score),
            detected_at=pd.to_datetime(recent.index[-1]),
            details={
                "left_shoulder_date": left_shoulder.date,
                "left_shoulder_price": left_shoulder.price,
                "neck1_date": neck1.date,
                "neck1_price": neck1.price,
                "head_date": head.date,
                "head_price": head.price,
                "neck2_date": neck2.date,
                "neck2_price": neck2.price,
                "right_shoulder_date": right_shoulder.date,
                "right_shoulder_price": right_shoulder.price,
                "neckline": neckline,
                "breakout_date": breakout_date,
                "latest_close": latest_close,
            },
        )
        if best is None or signal.score > best.score:
            best = signal

    return best


def detect_head_shoulders_top(frame: pd.DataFrame, symbol: str, params: dict[str, Any]) -> PatternSignal | None:
    recent = _recent(frame, _lookback_bars(params))
    if len(recent) < 80:
        return None

    settings = params.get("head_shoulders_top", {})
    pivots = find_pivots(recent, int(params.get("pivot_window", 3)))

    max_shoulder_diff = float(settings.get("max_shoulder_diff_pct", 0.12))
    max_neckline_diff = float(settings.get("max_neckline_diff_pct", 0.12))
    min_head_height = float(settings.get("min_head_height_pct", 0.06))
    min_pattern_depth = float(settings.get("min_pattern_depth_pct", 0.10))
    breakout_buffer = float(params.get("breakout_buffer_pct", 0.01))
    confirm_bars = _confirm_bars(params)
    min_rebound = float(params.get("min_rebound_pct", 0.04))

    best: PatternSignal | None = None
    for start in range(0, len(pivots) - 4):
        seq = pivots[start : start + 5]
        if [pivot.kind for pivot in seq] != ["high", "low", "high", "low", "high"]:
            continue

        left_shoulder, neck1, head, neck2, right_shoulder = seq
        shoulder_diff = pct_diff(left_shoulder.price, right_shoulder.price)
        neckline_diff = pct_diff(neck1.price, neck2.price)
        if shoulder_diff > max_shoulder_diff or neckline_diff > max_neckline_diff:
            continue

        shoulder_ceiling = max(left_shoulder.price, right_shoulder.price)
        if head.price <= shoulder_ceiling * (1 + min_head_height):
            continue

        neckline = (neck1.price + neck2.price) / 2
        pattern_depth = (head.price - neckline) / head.price
        if pattern_depth < min_pattern_depth:
            continue

        after_right = recent.iloc[right_shoulder.index + 1 :]
        if after_right.empty:
            continue

        latest_close = float(recent["Close"].iloc[-1])
        breakdown_level = neckline * (1 - breakout_buffer)
        breakdown_mask = after_right["Close"] <= breakdown_level
        breakdown_recent = False
        breakdown_date: pd.Timestamp | None = None
        if breakdown_mask.any():
            first_breakdown_date = pd.to_datetime(after_right.index[breakdown_mask.argmax()])
            breakdown_recent = (len(recent) - recent.index.get_loc(first_breakdown_date)) <= confirm_bars
            breakdown_date = first_breakdown_date

        active = latest_close <= right_shoulder.price * (1 - min_rebound / 2) and latest_close <= neckline * 1.12
        if not breakdown_recent and not active:
            continue

        recency_bonus = max(0, 18 - (len(recent) - right_shoulder.index) * 0.35)
        score = 38 + pattern_depth * 170
        score += (max_shoulder_diff - shoulder_diff) * 90
        score += (max_neckline_diff - neckline_diff) * 70
        score += recency_bonus
        status = "跌破颈线" if breakdown_recent else "右肩回落中"
        if breakdown_recent:
            score += 16

        signal = PatternSignal(
            symbol=symbol,
            pattern=PATTERN_HEAD_SHOULDERS_TOP,
            direction="bearish",
            status=status,
            score=clamp(score),
            detected_at=pd.to_datetime(recent.index[-1]),
            details={
                "left_shoulder_date": left_shoulder.date,
                "left_shoulder_price": left_shoulder.price,
                "neck1_date": neck1.date,
                "neck1_price": neck1.price,
                "head_date": head.date,
                "head_price": head.price,
                "neck2_date": neck2.date,
                "neck2_price": neck2.price,
                "right_shoulder_date": right_shoulder.date,
                "right_shoulder_price": right_shoulder.price,
                "neckline": neckline,
                "breakdown_date": breakdown_date,
                "latest_close": latest_close,
            },
        )
        if best is None or signal.score > best.score:
            best = signal

    return best


def detect_two_b(frame: pd.DataFrame, symbol: str, params: dict[str, Any]) -> list[PatternSignal]:
    recent = _recent(frame, _lookback_bars(params))
    settings = params.get("two_b", {})
    consolidation_days = _trading_days_to_bars(settings.get("consolidation_days", 8), params, 8)
    max_box_range = float(settings.get("max_box_range_pct", 0.08))
    break_pct = float(settings.get("break_pct", 0.01))
    reentry_buffer = float(settings.get("reentry_buffer_pct", 0.002))
    require_close_outside = bool(settings.get("require_break_close_outside", False))
    min_body_ratio = float(settings.get("min_body_pct", 0.45))
    min_break_body_ratio = float(settings.get("min_break_body_pct", min_body_ratio))
    min_reentry_body_ratio = float(settings.get("min_reentry_body_pct", min_body_ratio))
    confirm_bars = _confirm_bars(params)
    default_reentry_bars = confirm_bars if _bars_per_trading_day(params) > 1 else 1
    max_reentry_bars = max(1, min(confirm_bars, int(settings.get("max_reentry_bars", default_reentry_bars))))

    if len(recent) < consolidation_days + 3:
        return []

    best_bull: PatternSignal | None = None
    best_bear: PatternSignal | None = None
    first_break = max(consolidation_days, len(recent) - confirm_bars - 1)

    for break_idx in range(first_break, len(recent) - 1):
        box = recent.iloc[break_idx - consolidation_days : break_idx]
        break_bar = recent.iloc[break_idx]
        reentry_bar = recent.iloc[break_idx + 1]

        box_high = float(box["High"].max())
        box_low = float(box["Low"].min())
        reference = float(box["Close"].iloc[-1])
        if reference <= 0:
            continue
        box_range_pct = (box_high - box_low) / reference
        if box_range_pct <= 0 or box_range_pct > max_box_range:
            continue

        break_date = pd.to_datetime(recent.index[break_idx])
        reentry_date = pd.to_datetime(recent.index[break_idx + 1])
        latest_close = float(recent["Close"].iloc[-1])
        recency_bonus = max(0, 12 - (len(recent) - break_idx) * 0.6)

        break_open = float(break_bar["Open"])
        break_high = float(break_bar["High"])
        break_low = float(break_bar["Low"])
        break_close = float(break_bar["Close"])
        break_body_ratio = candle_body_ratio(break_open, break_high, break_low, break_close)
        broke_down = break_low <= box_low * (1 - break_pct)
        break_is_large_bearish = break_close < break_open and break_body_ratio >= min_break_body_ratio
        closed_down = break_close < box_low * (1 - reentry_buffer)
        reentry_open = float(reentry_bar["Open"])
        reentry_high = float(reentry_bar["High"])
        reentry_low = float(reentry_bar["Low"])
        reentry_close = float(reentry_bar["Close"])
        reentry_body_ratio = candle_body_ratio(reentry_open, reentry_high, reentry_low, reentry_close)
        reentry_is_large_bullish = reentry_close > reentry_open and reentry_body_ratio >= min_reentry_body_ratio
        gap_up = reentry_open > break_close * (1 + reentry_buffer)
        engulfed_break_body = reentry_close >= break_open * (1 + reentry_buffer)
        reentry_not_far_above = reentry_close <= box_high * 1.04
        gap_open_not_far_above = reentry_open <= box_high * 1.04
        returned_to_box_by_close = reentry_close >= box_low * (1 + reentry_buffer) and reentry_not_far_above
        returned_to_box_by_gap = gap_up and reentry_open >= box_low * (1 + reentry_buffer) and gap_open_not_far_above
        returned_to_box = returned_to_box_by_close
        reentered_up = returned_to_box
        reentry_price = reentry_close
        reentry_method = "gap_reentry" if gap_up else "close_reentry"
        if reentry_low < break_low:
            reentry_method = f"{reentry_method}_new_low"
        close_condition = closed_down or not require_close_outside
        if (
            broke_down
            and break_is_large_bearish
            and close_condition
            and reentry_is_large_bullish
            and reentered_up
            and reentry_not_far_above
        ):
            break_strength = (box_low - break_low) / box_low
            reentry_strength = (reentry_price - box_low) / max(box_high - box_low, 1e-9)
            score = 50 + (max_box_range - box_range_pct) * 140 + break_strength * 500 + reentry_strength * 16 + recency_bonus
            signal = PatternSignal(
                symbol=symbol,
                pattern=PATTERN_TWO_B_BOTTOM,
                direction="bullish",
                status="大阴跌破后大阳反包回区间",
                score=clamp(score),
                detected_at=reentry_date,
                details={
                    "box_start": pd.to_datetime(box.index[0]),
                    "box_end": pd.to_datetime(box.index[-1]),
                    "box_low": box_low,
                    "box_high": box_high,
                    "break_date": break_date,
                    "break_open": break_open,
                    "break_high": break_high,
                    "break_close": break_close,
                    "break_low": break_low,
                    "break_body_pct": break_body_ratio,
                    "reentry_date": reentry_date,
                    "reentry_open": reentry_open,
                    "reentry_high": reentry_high,
                    "reentry_low": reentry_low,
                    "reentry_close": reentry_close,
                    "reentry_body_pct": reentry_body_ratio,
                    "reentry_price": reentry_price,
                    "reentry_method": reentry_method,
                    "reentry_delay_bars": 1,
                    "reentry_gap_up": gap_up,
                    "reentry_engulfed_break_body": engulfed_break_body,
                    "reentry_returned_to_box": returned_to_box,
                    "latest_close": latest_close,
                },
            )
            if best_bull is None or signal.score > best_bull.score:
                best_bull = signal

        if (
            max_reentry_bars > 1
            and broke_down
            and break_is_large_bearish
            and close_condition
        ):
            last_reentry_idx = min(len(recent) - 1, break_idx + max_reentry_bars)
            for reentry_idx in range(break_idx + 2, last_reentry_idx + 1):
                reentry_bar = recent.iloc[reentry_idx]
                reentry_date = pd.to_datetime(recent.index[reentry_idx])
                reentry_open = float(reentry_bar["Open"])
                reentry_high = float(reentry_bar["High"])
                reentry_low = float(reentry_bar["Low"])
                reentry_close = float(reentry_bar["Close"])
                reentry_body_ratio = candle_body_ratio(reentry_open, reentry_high, reentry_low, reentry_close)
                reentry_is_large_bullish = reentry_close > reentry_open and reentry_body_ratio >= min_reentry_body_ratio
                gap_up = reentry_open > break_close * (1 + reentry_buffer)
                engulfed_break_body = reentry_close >= break_open * (1 + reentry_buffer)
                reentry_not_far_above = reentry_close <= box_high * 1.04
                gap_open_not_far_above = reentry_open <= box_high * 1.04
                returned_to_box_by_close = reentry_close >= box_low * (1 + reentry_buffer) and reentry_not_far_above
                returned_to_box_by_gap = gap_up and reentry_open >= box_low * (1 + reentry_buffer) and gap_open_not_far_above
                returned_to_box = returned_to_box_by_close
                reentered_up = returned_to_box
                reentry_price = reentry_close
                reentry_method = "gap_reentry" if gap_up else "close_reentry"
                if reentry_low < break_low:
                    reentry_method = f"{reentry_method}_new_low"
                if not (
                    reentry_is_large_bullish
                    and reentered_up
                    and reentry_not_far_above
                ):
                    continue

                break_strength = (box_low - break_low) / box_low
                reentry_strength = (reentry_price - box_low) / max(box_high - box_low, 1e-9)
                score = 50 + (max_box_range - box_range_pct) * 140 + break_strength * 500 + reentry_strength * 16 + recency_bonus
                signal = PatternSignal(
                    symbol=symbol,
                    pattern=PATTERN_TWO_B_BOTTOM,
                    direction="bullish",
                    status="大阴跌破后大阳反包回区间",
                    score=clamp(score),
                    detected_at=reentry_date,
                    details={
                        "box_start": pd.to_datetime(box.index[0]),
                        "box_end": pd.to_datetime(box.index[-1]),
                        "box_low": box_low,
                        "box_high": box_high,
                        "break_date": break_date,
                        "break_open": break_open,
                        "break_high": break_high,
                        "break_close": break_close,
                        "break_low": break_low,
                        "break_body_pct": break_body_ratio,
                        "reentry_date": reentry_date,
                        "reentry_open": reentry_open,
                        "reentry_high": reentry_high,
                        "reentry_low": reentry_low,
                        "reentry_close": reentry_close,
                        "reentry_body_pct": reentry_body_ratio,
                        "reentry_price": reentry_price,
                        "reentry_method": reentry_method,
                        "reentry_delay_bars": reentry_idx - break_idx,
                        "reentry_gap_up": gap_up,
                        "reentry_engulfed_break_body": engulfed_break_body,
                        "reentry_returned_to_box": returned_to_box,
                        "latest_close": latest_close,
                    },
                )
                if best_bull is None or signal.score > best_bull.score:
                    best_bull = signal
                break

        broke_up = break_high >= box_high * (1 + break_pct)
        closed_up = float(break_bar["Close"]) > box_high * (1 + reentry_buffer)
        reentry_open = float(reentry_bar["Open"])
        reentry_close = float(reentry_bar["Close"])
        reentered_down_by_close = reentry_close <= box_high * (1 - reentry_buffer)
        reentered_down_by_gap = (
            reentry_open <= box_high * (1 - reentry_buffer)
            and reentry_open < float(break_bar["Close"]) * (1 - reentry_buffer)
        )
        reentered_down = reentered_down_by_close or reentered_down_by_gap
        reentry_price = reentry_close if reentered_down_by_close else reentry_open
        reentry_method = "close" if reentered_down_by_close else "gap_open"
        reentry_not_far_below = reentry_close >= box_low * 0.96 or reentered_down_by_gap
        if broke_up and (closed_up or not require_close_outside) and reentered_down and reentry_not_far_below:
            break_strength = (float(break_bar["High"]) - box_high) / box_high
            reentry_strength = (box_high - reentry_price) / max(box_high - box_low, 1e-9)
            score = 50 + (max_box_range - box_range_pct) * 140 + break_strength * 500 + reentry_strength * 16 + recency_bonus
            signal = PatternSignal(
                symbol=symbol,
                pattern=PATTERN_TWO_B_TOP,
                direction="bearish",
                status="突破后跌回区间",
                score=clamp(score),
                detected_at=reentry_date,
                details={
                    "box_start": pd.to_datetime(box.index[0]),
                    "box_end": pd.to_datetime(box.index[-1]),
                    "box_low": box_low,
                    "box_high": box_high,
                    "break_date": break_date,
                    "break_high": float(break_bar["High"]),
                    "reentry_date": reentry_date,
                    "reentry_open": reentry_open,
                    "reentry_close": reentry_close,
                    "reentry_price": reentry_price,
                    "reentry_method": reentry_method,
                    "reentry_delay_bars": 1,
                    "latest_close": latest_close,
                },
            )
            if best_bear is None or signal.score > best_bear.score:
                best_bear = signal

        if max_reentry_bars > 1 and broke_up and (closed_up or not require_close_outside):
            last_reentry_idx = min(len(recent) - 1, break_idx + max_reentry_bars)
            for reentry_idx in range(break_idx + 2, last_reentry_idx + 1):
                reentry_bar = recent.iloc[reentry_idx]
                reentry_date = pd.to_datetime(recent.index[reentry_idx])
                reentry_open = float(reentry_bar["Open"])
                reentry_close = float(reentry_bar["Close"])
                reentered_down_by_close = reentry_close <= box_high * (1 - reentry_buffer)
                reentered_down_by_gap = (
                    reentry_open <= box_high * (1 - reentry_buffer)
                    and reentry_open < float(break_bar["Close"]) * (1 - reentry_buffer)
                )
                reentered_down = reentered_down_by_close or reentered_down_by_gap
                reentry_price = reentry_close if reentered_down_by_close else reentry_open
                reentry_method = "close" if reentered_down_by_close else "gap_open"
                reentry_not_far_below = reentry_close >= box_low * 0.96 or reentered_down_by_gap
                if not (reentered_down and reentry_not_far_below):
                    continue

                break_strength = (float(break_bar["High"]) - box_high) / box_high
                reentry_strength = (box_high - reentry_price) / max(box_high - box_low, 1e-9)
                score = 50 + (max_box_range - box_range_pct) * 140 + break_strength * 500 + reentry_strength * 16 + recency_bonus
                signal = PatternSignal(
                    symbol=symbol,
                    pattern=PATTERN_TWO_B_TOP,
                    direction="bearish",
                    status="突破后跌回区间",
                    score=clamp(score),
                    detected_at=reentry_date,
                    details={
                        "box_start": pd.to_datetime(box.index[0]),
                        "box_end": pd.to_datetime(box.index[-1]),
                        "box_low": box_low,
                        "box_high": box_high,
                        "break_date": break_date,
                        "break_high": float(break_bar["High"]),
                        "reentry_date": reentry_date,
                        "reentry_open": reentry_open,
                        "reentry_close": reentry_close,
                        "reentry_price": reentry_price,
                        "reentry_method": reentry_method,
                        "reentry_delay_bars": reentry_idx - break_idx,
                        "latest_close": latest_close,
                    },
                )
                if best_bear is None or signal.score > best_bear.score:
                    best_bear = signal
                break

    return [signal for signal in [best_bull, best_bear] if signal is not None]


def detect_shadow_streak(
    frame: pd.DataFrame,
    symbol: str,
    params: dict[str, Any],
    pattern: str,
    side: str,
) -> PatternSignal | None:
    recent = _recent(frame, _lookback_bars(params))
    settings = params.get("shadow_streak", {})
    days = _trading_days_to_bars(settings.get("days", 4), params, 4)
    min_shadow_pct = float(settings.get("min_shadow_pct", 0.5))
    # Spec: every bar in the window must be a long-shadow bar (no misses).
    # allowed_misses is kept configurable but defaults to 0.
    allowed_misses = max(0, int(settings.get("allowed_misses", 0)))
    required_days = max(1, days - allowed_misses)
    # Support/resistance alignment tolerance, as a fraction of price: the
    # window's extreme lows (support) / highs (resistance) must sit within this
    # band to count as "踩在同一条水平线上". Modifiable via config.
    level_tolerance_pct = float(settings.get("level_tolerance_pct", 0.015))
    # The relevant shadow must dominate the opposite one: lower shadow must be
    # longer than the upper shadow (and vice versa), so a "long lower leg" bar
    # is not confused with a high-volatility spinning top whose upper and lower
    # shadows are both long. dominance_ratio is the required multiple (default
    # 1.0 = strictly longer); raise it for a stronger requirement.
    dominance_ratio = max(0.0, float(settings.get("shadow_dominance_ratio", 1.0)))
    # The window must be a sideways consolidation, NOT part of a down/up move:
    # the bars' body midpoints ((open+close)/2) must all sit within a narrow
    # horizontal band, and they must not march steadily lower/higher. This is
    # what rejects "four long lower shadows that happen mid-downtrend". The band
    # width is a fraction of price, modifiable via config.
    sideways_tolerance_pct = float(settings.get("sideways_tolerance_pct", 0.02))
    confirm_bars = _confirm_bars(params)

    if days < 1 or len(recent) < days:
        return None

    opens = recent["Open"].to_numpy(dtype=float)
    highs = recent["High"].to_numpy(dtype=float)
    lows = recent["Low"].to_numpy(dtype=float)
    closes = recent["Close"].to_numpy(dtype=float)
    ranges = highs - lows

    # Shadow length measured relative to the candle BODY (实体), matching
    # "下影线长度 > 50% 实体": a bar qualifies when its shadow exceeds
    # min_shadow_pct of the body height |close - open|.
    bodies = np.abs(closes - opens)
    lower_shadow = np.minimum(opens, closes) - lows
    upper_shadow = highs - np.maximum(opens, closes)

    with np.errstate(divide="ignore", invalid="ignore"):
        lower_ratios = lower_shadow / bodies
        upper_ratios = upper_shadow / bodies

    # Doji-style bars (body ≈ 0) with a real shadow produce +inf; clip to a
    # finite cap so scoring/reporting stay sane. Flat bars (0/0 -> nan) and
    # zero-range bars never qualify.
    lower_ratios = np.clip(np.nan_to_num(lower_ratios, nan=0.0, posinf=SHADOW_RATIO_CAP, neginf=0.0), 0.0, SHADOW_RATIO_CAP)
    upper_ratios = np.clip(np.nan_to_num(upper_ratios, nan=0.0, posinf=SHADOW_RATIO_CAP, neginf=0.0), 0.0, SHADOW_RATIO_CAP)

    # The tested shadow must dominate the opposite shadow (下影 > 上影, or the
    # reverse for the upper-shadow pattern).
    if side == "lower":
        dominates = lower_shadow > upper_shadow * dominance_ratio
    else:
        dominates = upper_shadow > lower_shadow * dominance_ratio

    ratios = lower_ratios if side == "lower" else upper_ratios
    qualified = (ratios > min_shadow_pct) & (ranges > 0) & dominates
    first_end = max(days - 1, len(recent) - confirm_bars)
    best: PatternSignal | None = None

    for end_idx in range(first_end, len(recent)):
        start_idx = end_idx - days + 1
        if start_idx < 0:
            continue

        window_mask = qualified[start_idx : end_idx + 1]
        qualified_count = int(np.count_nonzero(window_mask))
        if qualified_count < required_days:
            continue

        # Alignment is measured on the BODY edge, not the shadow tip, and
        # ignores candle colour: support (lower shadows) tests the alignment of
        # each bar's body low = min(open, close); resistance (upper shadows)
        # tests the body high = max(open, close).
        if side == "lower":
            level_prices = np.minimum(opens[start_idx : end_idx + 1], closes[start_idx : end_idx + 1])
        else:
            level_prices = np.maximum(opens[start_idx : end_idx + 1], closes[start_idx : end_idx + 1])
        level_max = float(np.nanmax(level_prices))
        level_min = float(np.nanmin(level_prices))
        level_ref = (level_max + level_min) / 2.0
        level_spread = level_max - level_min
        level_spread_pct = level_spread / level_ref if level_ref else np.inf
        # The body edges must sit within the tolerance band to count as a
        # single horizontal support/resistance line.
        if level_spread_pct > level_tolerance_pct:
            continue

        # Sideways / consolidation check: the four bars must trade horizontally,
        # not step down (or up) as part of a trend. Use the body midpoints.
        mids = (opens[start_idx : end_idx + 1] + closes[start_idx : end_idx + 1]) / 2.0
        mid_ref = float(np.nanmean(mids))
        mid_spread = float(np.nanmax(mids) - np.nanmin(mids))
        mid_spread_pct = mid_spread / mid_ref if mid_ref else np.inf
        # Net drift from the first bar to the last, as a fraction of price;
        # a genuine consolidation drifts little either way.
        net_drift_pct = abs(float(mids[-1] - mids[0])) / mid_ref if mid_ref else np.inf
        if mid_spread_pct > sideways_tolerance_pct or net_drift_pct > sideways_tolerance_pct:
            continue

        window_ratios = ratios[start_idx : end_idx + 1]
        qualified_ratios = window_ratios[window_mask]
        avg_ratio = float(np.nanmean(qualified_ratios))
        min_ratio = float(np.nanmin(qualified_ratios))
        max_ratio = float(np.nanmax(qualified_ratios))
        avg_window_ratio = float(np.nanmean(window_ratios))
        min_window_ratio = float(np.nanmin(window_ratios))
        streak_start = pd.to_datetime(recent.index[start_idx])
        streak_end = pd.to_datetime(recent.index[end_idx])
        start_close = float(closes[start_idx])
        end_close = float(closes[end_idx])
        latest_close = float(closes[-1])
        streak_return = (end_close - start_close) / start_close if start_close else np.nan
        recency_bonus = max(0.0, 8.0 - (len(recent) - end_idx - 1) * 2.0)
        # Body-relative ratios are unbounded, so reward how far the shadows
        # clear the threshold but cap each contribution so a single doji-like
        # bar can't dominate the score.
        avg_excess = min(avg_ratio - min_shadow_pct, 1.0)
        min_excess = min(min_ratio - min_shadow_pct, 1.0)
        # Tighter alignment of the support/resistance line -> stronger signal.
        alignment_bonus = max(0.0, 1.0 - level_spread_pct / level_tolerance_pct) * 15.0 if level_tolerance_pct else 0.0
        score = (
            45.0
            + avg_excess * 25.0
            + min_excess * 25.0
            + max(0, qualified_count - required_days) * 4.0
            + alignment_bonus
            + recency_bonus
        )
        lower = side == "lower"
        line_word = "支撑" if lower else "压力"
        status = (
            f"连续{days}日{'下' if lower else '上'}影线>实体{min_shadow_pct:.0%}"
            f"，{line_word}位对齐(±{level_spread_pct:.1%})"
        )

        signal = PatternSignal(
            symbol=symbol,
            pattern=pattern,
            direction="bullish" if lower else "bearish",
            status=status,
            score=clamp(score),
            detected_at=streak_end,
            details={
                "streak_start": streak_start,
                "streak_end": streak_end,
                "shadow_side": side,
                "streak_days": days,
                "qualified_shadow_days": qualified_count,
                "required_shadow_days": required_days,
                "allowed_shadow_misses": allowed_misses,
                "min_shadow_pct": min_shadow_pct,
                "shadow_dominance_ratio": dominance_ratio,
                "level_tolerance_pct": level_tolerance_pct,
                "level_side": "body_low" if side == "lower" else "body_high",
                "level_ref_price": level_ref,
                "level_max_price": level_max,
                "level_min_price": level_min,
                "level_spread_pct": level_spread_pct,
                "sideways_tolerance_pct": sideways_tolerance_pct,
                "mid_spread_pct": mid_spread_pct,
                "net_drift_pct": net_drift_pct,
                "avg_shadow_pct": avg_ratio,
                "min_observed_shadow_pct": min_ratio,
                "max_observed_shadow_pct": max_ratio,
                "avg_window_shadow_pct": avg_window_ratio,
                "min_window_shadow_pct": min_window_ratio,
                "streak_start_close": start_close,
                "streak_end_close": end_close,
                "streak_return_pct": streak_return,
                "latest_close": latest_close,
            },
        )
        if best is None or signal.score > best.score:
            best = signal

    return best


def detect_fractal(
    frame: pd.DataFrame,
    symbol: str,
    params: dict[str, Any],
    pattern: str,
) -> PatternSignal | None:
    """Detect a Chan top/bottom fractal using only each bar's absolute High and Low."""
    recent = frame.dropna(subset=["High", "Low"]).copy()
    lookback_bars = _lookback_bars(params)
    if lookback_bars:
        recent = recent.tail(lookback_bars)
    if len(recent) < 3:
        return None

    highs = recent["High"].to_numpy(dtype=float)
    lows = recent["Low"].to_numpy(dtype=float)
    dates = pd.to_datetime(recent.index)
    first_end = max(2, len(recent) - _confirm_bars(params))
    is_top = pattern == PATTERN_TOP_FRACTAL

    # Return the most recently confirmed match. Open, Close and candle colour
    # are intentionally never read by this detector.
    for right_idx in range(len(recent) - 1, first_end - 1, -1):
        left_idx = right_idx - 2
        middle_idx = right_idx - 1
        left_high, middle_high, right_high = highs[left_idx : right_idx + 1]
        left_low, middle_low, right_low = lows[left_idx : right_idx + 1]

        if is_top:
            matched = (
                middle_high > left_high
                and middle_high > right_high
                and middle_low > left_low
                and middle_low > right_low
            )
        else:
            matched = (
                middle_high < left_high
                and middle_high < right_high
                and middle_low < left_low
                and middle_low < right_low
            )
        if not matched:
            continue

        direction = "bearish" if is_top else "bullish"
        fractal_name = "顶" if is_top else "底"
        return PatternSignal(
            symbol=symbol,
            pattern=pattern,
            direction=direction,
            status=f"三根K线高低点{fractal_name}分型已确认",
            score=75.0,
            detected_at=pd.to_datetime(dates[right_idx]),
            details={
                "left_date": pd.to_datetime(dates[left_idx]),
                "fractal_date": pd.to_datetime(dates[middle_idx]),
                "confirmation_date": pd.to_datetime(dates[right_idx]),
                "left_high": float(left_high),
                "left_low": float(left_low),
                "middle_high": float(middle_high),
                "middle_low": float(middle_low),
                "right_high": float(right_high),
                "right_low": float(right_low),
            },
        )

    return None


def scan_patterns(
    frame: pd.DataFrame,
    symbol: str,
    params: dict[str, Any],
    enabled_patterns: set[str] | None = None,
) -> list[PatternSignal]:
    enabled_patterns = normalize_enabled_patterns(enabled_patterns)
    signals: list[PatternSignal] = []
    high_low_bars = frame.dropna(subset=["High", "Low"])
    if high_low_bars.empty:
        return signals
    latest_bar_date = pd.to_datetime(high_low_bars.index[-1])

    if PATTERN_TOP_FRACTAL in enabled_patterns:
        signal = detect_fractal(frame, symbol, params, PATTERN_TOP_FRACTAL)
        if signal is not None:
            signals.append(signal)

    if PATTERN_BOTTOM_FRACTAL in enabled_patterns:
        signal = detect_fractal(frame, symbol, params, PATTERN_BOTTOM_FRACTAL)
        if signal is not None:
            signals.append(signal)

    if PATTERN_HEAD_SHOULDERS_BOTTOM in enabled_patterns:
        signal = detect_inverse_head_shoulders(frame, symbol, params)
        if signal is not None:
            signals.append(signal)

    if PATTERN_HEAD_SHOULDERS_TOP in enabled_patterns:
        signal = detect_head_shoulders_top(frame, symbol, params)
        if signal is not None:
            signals.append(signal)

    two_b_needed = {PATTERN_TWO_B_BOTTOM, PATTERN_TWO_B_TOP} & enabled_patterns
    if two_b_needed:
        signals.extend(signal for signal in detect_two_b(frame, symbol, params) if signal.pattern in two_b_needed)

    if PATTERN_FOUR_LOWER_SHADOW in enabled_patterns:
        signal = detect_shadow_streak(frame, symbol, params, PATTERN_FOUR_LOWER_SHADOW, "lower")
        if signal is not None:
            signals.append(signal)

    if PATTERN_FOUR_UPPER_SHADOW in enabled_patterns:
        signal = detect_shadow_streak(frame, symbol, params, PATTERN_FOUR_UPPER_SHADOW, "upper")
        if signal is not None:
            signals.append(signal)

    for signal in signals:
        signal.details.setdefault("latest_bar_date", latest_bar_date)

    return sorted(signals, key=lambda item: item.score, reverse=True)
