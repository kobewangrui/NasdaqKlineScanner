from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd


PATTERN_HEAD_SHOULDERS_BOTTOM = "头肩底"
PATTERN_HEAD_SHOULDERS_TOP = "头肩顶"
PATTERN_TWO_B_BOTTOM = "2B底部假突破"
PATTERN_TWO_B_BOTTOM_LEGACY = "2B底部假跌破"
PATTERN_TWO_B_TOP = "2B顶部假突破"
PATTERN_OPTIONS = [
    PATTERN_HEAD_SHOULDERS_BOTTOM,
    PATTERN_HEAD_SHOULDERS_TOP,
    PATTERN_TWO_B_BOTTOM,
    PATTERN_TWO_B_TOP,
]
DEFAULT_ENABLED_PATTERNS = {PATTERN_TWO_B_BOTTOM}
PATTERN_ALIASES = {PATTERN_TWO_B_BOTTOM_LEGACY: PATTERN_TWO_B_BOTTOM}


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
            "detected_at": self.detected_at.date().isoformat(),
        }
        for key, value in self.details.items():
            if isinstance(value, pd.Timestamp):
                record[key] = value.date().isoformat()
            elif isinstance(value, (np.integer, np.floating)):
                record[key] = float(value)
            else:
                record[key] = value
        return record


def pct_diff(a: float, b: float) -> float:
    base = min(abs(a), abs(b))
    if base == 0:
        return float("inf")
    return abs(a - b) / base


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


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


def _confirm_days(params: dict[str, Any]) -> int:
    try:
        days = int(params.get("confirm_days", 3))
    except (TypeError, ValueError):
        days = 3
    return max(1, min(3, days))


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
    recent = _recent(frame, int(params.get("lookback_days", 180)))
    if len(recent) < 80:
        return None

    settings = params.get("inverse_head_shoulders", {})
    pivots = find_pivots(recent, int(params.get("pivot_window", 3)))

    max_shoulder_diff = float(settings.get("max_shoulder_diff_pct", 0.12))
    max_neckline_diff = float(settings.get("max_neckline_diff_pct", 0.12))
    min_head_depth = float(settings.get("min_head_depth_pct", 0.06))
    min_pattern_depth = float(settings.get("min_pattern_depth_pct", 0.10))
    breakout_buffer = float(params.get("breakout_buffer_pct", 0.01))
    confirm_days = _confirm_days(params)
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
            breakout_recent = (len(recent) - recent.index.get_loc(first_breakout_date)) <= confirm_days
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
    recent = _recent(frame, int(params.get("lookback_days", 180)))
    if len(recent) < 80:
        return None

    settings = params.get("head_shoulders_top", {})
    pivots = find_pivots(recent, int(params.get("pivot_window", 3)))

    max_shoulder_diff = float(settings.get("max_shoulder_diff_pct", 0.12))
    max_neckline_diff = float(settings.get("max_neckline_diff_pct", 0.12))
    min_head_height = float(settings.get("min_head_height_pct", 0.06))
    min_pattern_depth = float(settings.get("min_pattern_depth_pct", 0.10))
    breakout_buffer = float(params.get("breakout_buffer_pct", 0.01))
    confirm_days = _confirm_days(params)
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
            breakdown_recent = (len(recent) - recent.index.get_loc(first_breakdown_date)) <= confirm_days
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
    recent = _recent(frame, int(params.get("lookback_days", 180)))
    settings = params.get("two_b", {})
    consolidation_days = int(settings.get("consolidation_days", 8))
    max_box_range = float(settings.get("max_box_range_pct", 0.08))
    break_pct = float(settings.get("break_pct", 0.01))
    reentry_buffer = float(settings.get("reentry_buffer_pct", 0.002))
    require_close_outside = bool(settings.get("require_break_close_outside", False))
    confirm_days = _confirm_days(params)

    if len(recent) < consolidation_days + 3:
        return []

    best_bull: PatternSignal | None = None
    best_bear: PatternSignal | None = None
    first_break = max(consolidation_days, len(recent) - confirm_days - 1)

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

        broke_down = float(break_bar["Low"]) <= box_low * (1 - break_pct)
        closed_down = float(break_bar["Close"]) < box_low * (1 - reentry_buffer)
        reentered_up = float(reentry_bar["Close"]) >= box_low * (1 + reentry_buffer)
        reentry_not_far_above = float(reentry_bar["Close"]) <= box_high * 1.04
        if broke_down and (closed_down or not require_close_outside) and reentered_up and reentry_not_far_above:
            break_strength = (box_low - float(break_bar["Low"])) / box_low
            reentry_strength = (float(reentry_bar["Close"]) - box_low) / max(box_high - box_low, 1e-9)
            score = 50 + (max_box_range - box_range_pct) * 140 + break_strength * 500 + reentry_strength * 16 + recency_bonus
            signal = PatternSignal(
                symbol=symbol,
                pattern=PATTERN_TWO_B_BOTTOM,
                direction="bullish",
                status="跌破后拉回区间",
                score=clamp(score),
                detected_at=reentry_date,
                details={
                    "box_start": pd.to_datetime(box.index[0]),
                    "box_end": pd.to_datetime(box.index[-1]),
                    "box_low": box_low,
                    "box_high": box_high,
                    "break_date": break_date,
                    "break_low": float(break_bar["Low"]),
                    "reentry_date": reentry_date,
                    "reentry_close": float(reentry_bar["Close"]),
                    "latest_close": latest_close,
                },
            )
            if best_bull is None or signal.score > best_bull.score:
                best_bull = signal

        broke_up = float(break_bar["High"]) >= box_high * (1 + break_pct)
        closed_up = float(break_bar["Close"]) > box_high * (1 + reentry_buffer)
        reentered_down = float(reentry_bar["Close"]) <= box_high * (1 - reentry_buffer)
        reentry_not_far_below = float(reentry_bar["Close"]) >= box_low * 0.96
        if broke_up and (closed_up or not require_close_outside) and reentered_down and reentry_not_far_below:
            break_strength = (float(break_bar["High"]) - box_high) / box_high
            reentry_strength = (box_high - float(reentry_bar["Close"])) / max(box_high - box_low, 1e-9)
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
                    "reentry_close": float(reentry_bar["Close"]),
                    "latest_close": latest_close,
                },
            )
            if best_bear is None or signal.score > best_bear.score:
                best_bear = signal

    return [signal for signal in [best_bull, best_bear] if signal is not None]


def scan_patterns(
    frame: pd.DataFrame,
    symbol: str,
    params: dict[str, Any],
    enabled_patterns: set[str] | None = None,
) -> list[PatternSignal]:
    enabled_patterns = normalize_enabled_patterns(enabled_patterns)
    signals: list[PatternSignal] = []
    latest_bar_date = pd.to_datetime(frame.dropna(subset=["Open", "High", "Low", "Close"]).index[-1])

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

    for signal in signals:
        signal.details.setdefault("latest_bar_date", latest_bar_date)

    return sorted(signals, key=lambda item: item.score, reverse=True)
