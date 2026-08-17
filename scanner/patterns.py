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


def _configured_bar_count(value: Any) -> int | None:
    """Return an explicit K-line count, or None when the setting is blank."""
    if value is None or value == "":
        return None
    try:
        bars = int(value)
    except (TypeError, ValueError):
        return None
    return max(1, bars)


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
    break_pct = max(0.0, float(settings.get("break_pct", 0.01)))
    max_break_pct = max(break_pct, float(settings.get("max_break_pct", 0.05)))
    reentry_buffer = max(0.0, float(settings.get("reentry_buffer_pct", 0.002)))
    require_close_outside = bool(settings.get("require_break_close_outside", False))
    min_body_ratio = float(settings.get("min_body_pct", 0.45))
    min_break_body_ratio = float(settings.get("min_break_body_pct", min_body_ratio))
    min_reentry_body_ratio = float(settings.get("min_reentry_body_pct", min_body_ratio))
    min_box_position = float(settings.get("min_reentry_box_position", 0.55))
    max_extension = float(settings.get("max_reentry_extension_pct", 0.04))
    max_trend_slope = float(settings.get("max_trend_slope_pct", 0.035))
    max_directional_bars = max(1, int(settings.get("max_directional_bars", 5)))
    min_contraction = max(0.0, float(settings.get("min_box_contraction", 0.0)))
    confirm_bars = _confirm_bars(params)
    default_reentry_bars = confirm_bars if _bars_per_trading_day(params) > 1 else 1
    max_reentry_bars = max(1, min(confirm_bars, int(settings.get("max_reentry_bars", default_reentry_bars))))

    if len(recent) < consolidation_days + 3:
        return []

    def box_is_quality(box: pd.DataFrame, box_low: float, box_high: float, reference: float) -> bool:
        if reference <= 0 or box_high <= box_low:
            return False
        box_range_pct = (box_high - box_low) / reference
        if box_range_pct <= 0 or box_range_pct > max_box_range:
            return False
        closes = box["Close"].to_numpy(dtype=float)
        if len(closes) >= 2:
            slope = abs(float(closes[-1] - closes[0])) / reference
            if slope > max_trend_slope:
                return False
            diffs = np.sign(np.diff(closes))
            longest = current = 0
            previous = None
            for direction in diffs:
                if direction == 0:
                    current = 0
                    previous = None
                elif direction == previous:
                    current += 1
                else:
                    current = 1
                previous = direction
                longest = max(longest, current)
            if longest > max_directional_bars:
                return False
        if min_contraction > 0 and len(box) >= 4:
            half = len(box) // 2
            first_range = float(box.iloc[:half]["High"].max() - box.iloc[:half]["Low"].min())
            second_range = float(box.iloc[half:]["High"].max() - box.iloc[half:]["Low"].min())
            if first_range <= 0 or second_range > first_range * (1 - min_contraction):
                return False
        return True

    best_bull: PatternSignal | None = None
    best_bear: PatternSignal | None = None
    first_break = max(consolidation_days, len(recent) - confirm_bars - max_reentry_bars)

    for break_idx in range(first_break, len(recent) - 1):
        box = recent.iloc[break_idx - consolidation_days : break_idx]
        box_high = float(box["High"].max())
        box_low = float(box["Low"].min())
        reference = float(box["Close"].iloc[-1])
        if not box_is_quality(box, box_low, box_high, reference):
            continue
        box_width = max(box_high - box_low, 1e-9)
        box_range_pct = box_width / reference
        break_bar = recent.iloc[break_idx]
        break_date = pd.to_datetime(recent.index[break_idx])
        latest_close = float(recent["Close"].iloc[-1])
        recency_bonus = max(0, 12 - (len(recent) - break_idx) * 0.6)

        bo, bh, bl, bc = (float(break_bar[c]) for c in ["Open", "High", "Low", "Close"])
        break_body = candle_body_ratio(bo, bh, bl, bc)
        down_break = (box_low - bl) / box_low if box_low > 0 else 0.0
        up_break = (bh - box_high) / box_high if box_high > 0 else 0.0
        bottom_break_ok = (
            bl <= box_low * (1 - break_pct)
            and down_break <= max_break_pct
            and bc < bo
            and break_body >= min_break_body_ratio
            and (bc < box_low * (1 - reentry_buffer) or not require_close_outside)
        )
        top_break_ok = (
            bh >= box_high * (1 + break_pct)
            and up_break <= max_break_pct
            and bc > bo
            and break_body >= min_break_body_ratio
            and (bc > box_high * (1 + reentry_buffer) or not require_close_outside)
        )

        def build_signal(direction: str, reentry_idx: int) -> PatternSignal | None:
            bar = recent.iloc[reentry_idx]
            date = pd.to_datetime(recent.index[reentry_idx])
            ro, rh, rl, rc = (float(bar[c]) for c in ["Open", "High", "Low", "Close"])
            body = candle_body_ratio(ro, rh, rl, rc)
            is_bottom = direction == "bottom"
            directional_ok = (rc > ro) if is_bottom else (rc < ro)
            if not directional_ok or body < min_reentry_body_ratio:
                return None
            gap_reentry = (ro > bc * (1 + reentry_buffer)) if is_bottom else (ro < bc * (1 - reentry_buffer))
            if is_bottom:
                close_in_box = rc >= box_low * (1 + reentry_buffer) and rc <= box_high * (1 + max_extension)
                gap_in_box = gap_reentry and ro >= box_low * (1 + reentry_buffer) and ro <= box_high * (1 + max_extension)
                position = (rc - box_low) / box_width
                # A gap-open can reclaim the box immediately, but confirmation
                # still needs to close no lower than the box's reclaim band and
                # not run materially above it.
                close_within_extension = rc >= box_low * (1 + reentry_buffer) and rc <= box_high * (1 + max_extension)
                returned = close_within_extension and (close_in_box or gap_in_box)
                position_ok = position >= min_box_position
                method = "gap_reentry" if gap_reentry and gap_in_box else "close_reentry"
                if rl < bl:
                    method += "_new_low"
                price = rc if close_in_box else ro
                engulfed = rc >= bo * (1 + reentry_buffer)
                status = "大阴跌破后大阳反包回区间"
                pattern, signal_direction = PATTERN_TWO_B_BOTTOM, "bullish"
                break_strength = down_break
                reentry_strength = position
            else:
                close_in_box = rc <= box_high * (1 - reentry_buffer) and rc >= box_low * (1 - max_extension)
                gap_in_box = gap_reentry and ro <= box_high * (1 - reentry_buffer) and ro >= box_low * (1 - max_extension)
                position = (rc - box_low) / box_width
                # Mirror the bottom rule: gap-open recovery is valid only when
                # the confirming close remains within the lower reclaim band.
                close_within_extension = rc <= box_high * (1 - reentry_buffer) and rc >= box_low * (1 - max_extension)
                returned = close_within_extension and (close_in_box or gap_in_box)
                position_ok = position <= (1 - min_box_position)
                method = "gap_open" if gap_reentry and gap_in_box else "close"
                if rh > bh:
                    method += "_new_high"
                price = rc if close_in_box else ro
                engulfed = rc <= bo * (1 - reentry_buffer)
                status = "大阳突破后大阴反包回区间"
                pattern, signal_direction = PATTERN_TWO_B_TOP, "bearish"
                break_strength = up_break
                reentry_strength = 1 - position
            if not returned or not position_ok:
                return None
            score = 52 + (max_box_range - box_range_pct) * 160 + break_strength * 420 + reentry_strength * 18 + recency_bonus
            return PatternSignal(
                symbol=symbol,
                pattern=pattern,
                direction=signal_direction,
                status=status,
                score=clamp(score),
                detected_at=date,
                details={
                    "box_start": pd.to_datetime(box.index[0]),
                    "box_end": pd.to_datetime(box.index[-1]),
                    "box_low": box_low,
                    "box_high": box_high,
                    "box_range_pct": box_range_pct,
                    "break_date": break_date,
                    "break_open": bo,
                    "break_high": bh,
                    "break_low": bl,
                    "break_close": bc,
                    "break_body_pct": break_body,
                    "break_penetration_pct": break_strength,
                    "reentry_date": date,
                    "reentry_open": ro,
                    "reentry_high": rh,
                    "reentry_low": rl,
                    "reentry_close": rc,
                    "reentry_body_pct": body,
                    "reentry_price": price,
                    "reentry_box_position": position,
                    "reentry_method": method,
                    "reentry_delay_bars": reentry_idx - break_idx,
                    "reentry_gap_up": gap_reentry if is_bottom else False,
                    "reentry_gap_down": gap_reentry if not is_bottom else False,
                    "reentry_engulfed_break_body": engulfed,
                    "reentry_returned_to_box": returned,
                    "latest_close": latest_close,
                },
            )

        if bottom_break_ok:
            for reentry_idx in range(break_idx + 1, min(len(recent), break_idx + max_reentry_bars + 1)):
                signal = build_signal("bottom", reentry_idx)
                if signal is not None and (best_bull is None or signal.score > best_bull.score):
                    best_bull = signal
                if signal is not None:
                    break
        if top_break_ok:
            for reentry_idx in range(break_idx + 1, min(len(recent), break_idx + max_reentry_bars + 1)):
                signal = build_signal("top", reentry_idx)
                if signal is not None and (best_bear is None or signal.score > best_bear.score):
                    best_bear = signal
                if signal is not None:
                    break

    return [signal for signal in [best_bull, best_bear] if signal is not None]


def _detect_shadow_streak_legacy(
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
    # The relevant shadow must dominate the opposite one: lower shadow must be
    # longer than the upper shadow (and vice versa), so a "long lower leg" bar
    # is not confused with a high-volatility spinning top whose upper and lower
    # shadows are both long. dominance_ratio is the required multiple (default
    # 1.0 = strictly longer); raise it for a stronger requirement.
    dominance_ratio = max(0.0, float(settings.get("shadow_dominance_ratio", 1.0)))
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
        score = (
            45.0
            + avg_excess * 25.0
            + min_excess * 25.0
            + max(0, qualified_count - required_days) * 4.0
            + recency_bonus
        )
        lower = side == "lower"
        status = f"连续{days}日{'下' if lower else '上'}影线>实体{min_shadow_pct:.0%}"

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


def detect_shadow_streak(
    frame: pd.DataFrame,
    symbol: str,
    params: dict[str, Any],
    pattern: str,
    side: str,
) -> PatternSignal | None:
    """Detect repeated rejection wicks around one support/resistance band.

    ``days`` keeps the historical trading-day semantics.  ``bars`` is an
    explicit override, which is useful on 4H data where the chart pattern is
    defined by four candles rather than four trading days (eight candles).
    """
    recent = _recent(frame, _lookback_bars(params))
    settings = params.get("shadow_streak", {})
    explicit_bars = _configured_bar_count(settings.get("bars"))
    window_bars = explicit_bars or _trading_days_to_bars(settings.get("days", 4), params, 4)
    min_shadow_pct = float(settings.get("min_shadow_pct", 0.5))
    allowed_misses = max(0, int(settings.get("allowed_misses", 0)))
    required_bars = max(1, window_bars - allowed_misses)
    dominance_ratio = max(0.0, float(settings.get("shadow_dominance_ratio", 1.0)))
    level_tolerance_pct = max(0.0, float(settings.get("level_tolerance_pct", 0.015)))
    sideways_tolerance_pct = max(0.0, float(settings.get("sideways_tolerance_pct", 0.02)))
    max_body_range_pct = settings.get("max_body_range_pct")
    max_body_range_pct = None if max_body_range_pct in (None, "") else max(0.0, float(max_body_range_pct))
    tip_tolerance_pct = settings.get("tip_tolerance_pct")
    tip_tolerance_pct = None if tip_tolerance_pct in (None, "") else max(0.0, float(tip_tolerance_pct))
    min_close_location = settings.get("min_close_location")
    min_close_location = None if min_close_location in (None, "") else max(0.0, min(1.0, float(min_close_location)))
    confirm_bars = _confirm_bars(params)

    if window_bars < 1 or len(recent) < window_bars:
        return None

    opens = recent["Open"].to_numpy(dtype=float)
    highs = recent["High"].to_numpy(dtype=float)
    lows = recent["Low"].to_numpy(dtype=float)
    closes = recent["Close"].to_numpy(dtype=float)
    ranges = highs - lows
    bodies = np.abs(closes - opens)
    lower_shadow = np.minimum(opens, closes) - lows
    upper_shadow = highs - np.maximum(opens, closes)

    with np.errstate(divide="ignore", invalid="ignore"):
        lower_ratios = lower_shadow / bodies
        upper_ratios = upper_shadow / bodies
    lower_ratios = np.clip(np.nan_to_num(lower_ratios, nan=0.0, posinf=SHADOW_RATIO_CAP, neginf=0.0), 0.0, SHADOW_RATIO_CAP)
    upper_ratios = np.clip(np.nan_to_num(upper_ratios, nan=0.0, posinf=SHADOW_RATIO_CAP, neginf=0.0), 0.0, SHADOW_RATIO_CAP)

    if side == "lower":
        dominates = lower_shadow > upper_shadow * dominance_ratio
        ratios = lower_ratios
        level_values_all = np.minimum(opens, closes)
        tip_values_all = lows
    else:
        dominates = upper_shadow > lower_shadow * dominance_ratio
        ratios = upper_ratios
        level_values_all = np.maximum(opens, closes)
        tip_values_all = highs

    body_range_ratios = np.divide(bodies, ranges, out=np.zeros_like(bodies), where=ranges > 0)
    close_locations = np.divide(closes - lows, ranges, out=np.zeros_like(closes), where=ranges > 0)
    qualified = (ratios > min_shadow_pct) & (ranges > 0) & (bodies > 0) & dominates
    if max_body_range_pct is not None:
        qualified &= body_range_ratios <= max_body_range_pct
    if min_close_location is not None:
        close_location_ok = (
            close_locations >= min_close_location
            if side == "lower"
            else close_locations <= 1.0 - min_close_location
        )
        qualified &= close_location_ok

    first_end = max(window_bars - 1, len(recent) - confirm_bars)
    best: PatternSignal | None = None
    for end_idx in range(first_end, len(recent)):
        start_idx = end_idx - window_bars + 1
        if start_idx < 0:
            continue
        window_mask = qualified[start_idx : end_idx + 1]
        qualified_count = int(np.count_nonzero(window_mask))
        if qualified_count < required_bars:
            continue

        window_ratios = ratios[start_idx : end_idx + 1]
        qualified_ratios = window_ratios[window_mask]
        level_values = level_values_all[start_idx : end_idx + 1][window_mask]
        midpoint_values = ((opens + closes) / 2.0)[start_idx : end_idx + 1][window_mask]
        tip_values = tip_values_all[start_idx : end_idx + 1][window_mask]
        if level_values.size == 0:
            continue
        level_reference = float(np.median(level_values))
        midpoint_reference = float(np.median(midpoint_values))
        tip_reference = float(np.median(tip_values))
        if min(level_reference, midpoint_reference, tip_reference) <= 0:
            continue
        level_spread_pct = float((np.max(level_values) - np.min(level_values)) / level_reference)
        mid_spread_pct = float((np.max(midpoint_values) - np.min(midpoint_values)) / midpoint_reference)
        net_drift_pct = float(abs(midpoint_values[-1] - midpoint_values[0]) / midpoint_reference)
        tip_spread_pct = float((np.max(tip_values) - np.min(tip_values)) / tip_reference)
        if level_spread_pct > level_tolerance_pct or mid_spread_pct > sideways_tolerance_pct or net_drift_pct > sideways_tolerance_pct:
            continue
        if tip_tolerance_pct is not None and tip_spread_pct > tip_tolerance_pct:
            continue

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
        avg_excess = min(avg_ratio - min_shadow_pct, 1.0)
        min_excess = min(min_ratio - min_shadow_pct, 1.0)
        geometry_bonus = max(0.0, level_tolerance_pct - level_spread_pct) * 120
        geometry_bonus += max(0.0, sideways_tolerance_pct - mid_spread_pct) * 80
        geometry_bonus += max(0.0, sideways_tolerance_pct - net_drift_pct) * 60
        if tip_tolerance_pct is not None:
            geometry_bonus += max(0.0, tip_tolerance_pct - tip_spread_pct) * 80
        score = 45.0 + avg_excess * 25.0 + min_excess * 25.0
        score += max(0, qualified_count - required_bars) * 4.0 + recency_bonus + geometry_bonus

        lower = side == "lower"
        signal = PatternSignal(
            symbol=symbol,
            pattern=pattern,
            direction="bullish" if lower else "bearish",
            status=f"连续{window_bars}根{'下' if lower else '上'}影线>实体{min_shadow_pct:.0%}",
            score=clamp(score),
            detected_at=streak_end,
            details={
                "streak_start": streak_start,
                "streak_end": streak_end,
                "shadow_side": side,
                "streak_days": window_bars,
                "window_bars": window_bars,
                "kline_interval": str(params.get("kline_interval", "1d")),
                "qualified_shadow_days": qualified_count,
                "required_shadow_days": required_bars,
                "required_window_bars": required_bars,
                "allowed_shadow_misses": allowed_misses,
                "min_shadow_pct": min_shadow_pct,
                "shadow_dominance_ratio": dominance_ratio,
                "avg_shadow_pct": avg_ratio,
                "min_observed_shadow_pct": min_ratio,
                "max_observed_shadow_pct": max_ratio,
                "avg_window_shadow_pct": avg_window_ratio,
                "min_window_shadow_pct": min_window_ratio,
                "level_side": "body_low" if lower else "body_high",
                "level_ref_price": level_reference,
                "level_min_price": float(np.min(level_values)),
                "level_max_price": float(np.max(level_values)),
                "level_spread_pct": level_spread_pct,
                "level_tolerance_pct": level_tolerance_pct,
                "sideways_tolerance_pct": sideways_tolerance_pct,
                "mid_spread_pct": mid_spread_pct,
                "net_drift_pct": net_drift_pct,
                "tip_ref_price": tip_reference,
                "tip_spread_pct": tip_spread_pct,
                "tip_tolerance_pct": tip_tolerance_pct,
                "max_body_range_pct": max_body_range_pct,
                "min_close_location": min_close_location,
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
