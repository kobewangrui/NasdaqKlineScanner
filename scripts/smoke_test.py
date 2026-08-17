from __future__ import annotations

import numpy as np
import pandas as pd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.charts import make_tradingview_chart_html
from scanner.patterns import (
    PATTERN_BOTTOM_FRACTAL,
    PATTERN_FOUR_LOWER_SHADOW,
    PATTERN_FOUR_UPPER_SHADOW,
    PATTERN_HEAD_SHOULDERS_TOP,
    PATTERN_TWO_B_BOTTOM,
    PATTERN_TWO_B_TOP,
    PATTERN_TOP_FRACTAL,
    scan_patterns,
)


def make_frame(close: list[float]) -> pd.DataFrame:
    index = pd.bdate_range("2025-01-01", periods=len(close))
    close_array = np.array(close, dtype=float)
    open_array = np.r_[close_array[0], close_array[:-1]]
    high = close_array * 1.01
    low = close_array * 0.99
    volume = np.linspace(1_000_000, 2_000_000, len(close_array))
    return pd.DataFrame(
        {
            "Open": open_array,
            "High": high,
            "Low": low,
            "Close": close_array,
            "Volume": volume,
        },
        index=index,
    )


def test_two_b() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    frame.loc[frame.index[-4], "Low"] = 96.5
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    assert any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_bottom_gap_open_reentry() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 102.0, 101.0, 102.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "Low"] = 96.5
    frame.loc[reentry_idx, "Open"] = 100.5
    frame.loc[reentry_idx, "High"] = 102.2
    frame.loc[reentry_idx, "Low"] = 100.4
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    bottom = next((signal for signal in signals if signal.pattern == PATTERN_TWO_B_BOTTOM), None)
    assert bottom is not None, [signal.pattern for signal in signals]
    assert bottom.details.get("reentry_method") == "gap_reentry", bottom.details
    assert bottom.details.get("reentry_engulfed_break_body") is True, bottom.details


def test_two_b_bottom_allows_reentry_new_low() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 100.7, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "Low"] = 96.5
    frame.loc[reentry_idx, "Open"] = 97.8
    frame.loc[reentry_idx, "Low"] = 96.0
    frame.loc[reentry_idx, "Close"] = 101.2
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    bottom = next((signal for signal in signals if signal.pattern == PATTERN_TWO_B_BOTTOM), None)
    assert bottom is not None, [signal.pattern for signal in signals]
    assert bottom.details.get("reentry_method") == "close_reentry_new_low", bottom.details


def test_two_b_four_hour_uses_trading_day_windows() -> None:
    box = [100.0, 100.4, 99.9, 100.3, 100.1, 100.5, 100.0, 100.2] * 2
    close = [98.0, 99.0, 100.0, 100.2, *box, 98.2, 101.4, 101.0, 101.2, 101.5, 101.8]
    frame = make_frame(close)
    break_idx = frame.index[-6]
    frame.loc[break_idx, "Low"] = 96.5
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "kline_interval": "4h",
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    assert any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_bottom_rejects_reentry_without_return_to_box() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 98.8, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    frame.loc[break_idx, "Low"] = 96.5
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_bottom_rejects_gap_far_above_box() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 110.0, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "Low"] = 96.5
    frame.loc[reentry_idx, ["Open", "High", "Low", "Close"]] = [108.0, 111.0, 107.5, 110.0]
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_bottom_rejects_gap_open_with_far_close() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 110.0, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "Low"] = 96.5
    frame.loc[reentry_idx, ["Open", "High", "Low", "Close"]] = [100.5, 111.0, 100.4, 110.0]
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
        enabled_patterns={PATTERN_TWO_B_BOTTOM},
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_allows_delayed_reentry_when_configured() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 98.8, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-5]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "Low"] = 96.5
    frame.loc[reentry_idx, ["Open", "High", "Low", "Close"]] = [98.9, 102.0, 98.5, 101.4]
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {
                "consolidation_days": 8,
                "max_box_range_pct": 0.08,
                "break_pct": 0.01,
                "max_reentry_bars": 2,
            },
        },
        enabled_patterns={PATTERN_TWO_B_BOTTOM},
    )
    bottom = next((signal for signal in signals if signal.pattern == PATTERN_TWO_B_BOTTOM), None)
    assert bottom is not None, [signal.pattern for signal in signals]
    assert bottom.details.get("reentry_delay_bars") == 2, bottom.details


def test_two_b_bottom_rejects_non_bearish_break() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    frame.loc[break_idx, "Open"] = 97.5
    frame.loc[break_idx, "Low"] = 96.5
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_bottom_rejects_non_bullish_reentry() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "Low"] = 96.5
    frame.loc[reentry_idx, "Open"] = 101.0
    frame.loc[reentry_idx, "Close"] = 100.7
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_top_gap_open_reentry() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 103.5, 103.0, 101.0, 100.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "High"] = 104.5
    frame.loc[reentry_idx, "Open"] = 101.5
    frame.loc[reentry_idx, "High"] = 102.0
    frame.loc[reentry_idx, "Low"] = 100.2
    frame.loc[reentry_idx, "Close"] = 100.3
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
        enabled_patterns={PATTERN_TWO_B_TOP},
    )
    top = next((signal for signal in signals if signal.pattern == PATTERN_TWO_B_TOP), None)
    assert top is not None, [signal.pattern for signal in signals]
    assert top.details.get("reentry_method") == "gap_open", top.details


def test_two_b_top_rejects_gap_open_with_far_close() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 103.5, 94.0, 101.0, 100.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    reentry_idx = frame.index[-3]
    frame.loc[break_idx, "High"] = 104.5
    frame.loc[reentry_idx, ["Open", "High", "Low", "Close"]] = [101.5, 102.0, 93.0, 94.0]
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
        enabled_patterns={PATTERN_TWO_B_TOP},
    )
    assert not any(signal.pattern == PATTERN_TWO_B_TOP for signal in signals), [signal.pattern for signal in signals]


def test_two_b_rejects_deep_break() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 90.0, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    frame.loc[break_idx, "Low"] = 88.0
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
        enabled_patterns={PATTERN_TWO_B_BOTTOM},
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_two_b_rejects_strong_box_trend() -> None:
    close = [100, 101, 102, 103, 104, 105, 106, 107, 98.2, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    break_idx = frame.index[-4]
    frame.loc[break_idx, "Low"] = 96.5
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.20, "break_pct": 0.01},
        },
        enabled_patterns={PATTERN_TWO_B_BOTTOM},
    )
    assert not any(signal.pattern == PATTERN_TWO_B_BOTTOM for signal in signals), [signal.pattern for signal in signals]


def test_head_shoulders_top() -> None:
    prelude = list(np.linspace(92, 106, 70))
    top = [108, 114, 120, 116, 110, 116, 126, 135, 128, 118, 112, 116, 121, 117, 108, 100, 96]
    frame = make_frame([*prelude, *top])
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 140,
            "pivot_window": 2,
            "confirm_days": 20,
            "head_shoulders_top": {"min_head_height_pct": 0.05},
        },
        enabled_patterns={PATTERN_HEAD_SHOULDERS_TOP},
    )
    assert any(signal.pattern == PATTERN_HEAD_SHOULDERS_TOP for signal in signals), [signal.pattern for signal in signals]


def test_top_fractal_uses_only_high_and_low() -> None:
    frame = make_frame([100, 100, 100, 100, 100])
    frame.loc[frame.index[-3:], ["High", "Low"]] = [
        [110.0, 95.0],
        [115.0, 101.0],
        [112.0, 97.0],
    ]
    frame.loc[frame.index[-3:], ["Open", "Close"]] = np.nan

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1},
        enabled_patterns={PATTERN_TOP_FRACTAL},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_TOP_FRACTAL), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details["fractal_date"] == frame.index[-2]
    assert signal.detected_at == frame.index[-1]


def test_bottom_fractal_ignores_candle_colours() -> None:
    frame = make_frame([100, 100, 100, 100, 100])
    frame.loc[frame.index[-3:], ["High", "Low"]] = [
        [115.0, 95.0],
        [110.0, 90.0],
        [114.0, 93.0],
    ]
    frame.loc[frame.index[-3:], ["Open", "Close"]] = [
        [114.0, 96.0],
        [91.0, 109.0],
        [113.0, 94.0],
    ]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1},
        enabled_patterns={PATTERN_BOTTOM_FRACTAL},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_BOTTOM_FRACTAL), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details["middle_high"] == 110.0
    assert signal.details["middle_low"] == 90.0


def test_fractal_requires_strict_high_and_low_ordering() -> None:
    top_frame = make_frame([100, 100, 100])
    top_frame.loc[:, ["High", "Low"]] = [[110.0, 95.0], [115.0, 101.0], [115.0, 97.0]]
    bottom_frame = make_frame([100, 100, 100])
    bottom_frame.loc[:, ["High", "Low"]] = [[115.0, 90.0], [110.0, 90.0], [114.0, 93.0]]

    top_signals = scan_patterns(
        top_frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1},
        enabled_patterns={PATTERN_TOP_FRACTAL},
    )
    bottom_signals = scan_patterns(
        bottom_frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1},
        enabled_patterns={PATTERN_BOTTOM_FRACTAL},
    )
    assert not top_signals
    assert not bottom_signals


def test_four_lower_shadow_streak() -> None:
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.5, 97.0, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("avg_shadow_pct", 0) > 0.5, signal.details


def test_four_lower_shadow_streak_rejects_one_miss() -> None:
    # Spec default: every bar must be a long-shadow bar. One short-shadow bar
    # in the most-recent window breaks the whole formation. confirm_days=1 pins
    # the check to exactly the last four bars.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.5, 97.0, 101.0]
    # Third-from-last bar has almost no lower shadow -> disqualifies the streak.
    frame.loc[frame.index[-2], ["Open", "High", "Low", "Close"]] = [100.0, 101.0, 99.8, 100.5]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_requires_aligned_body_lows() -> None:
    # All four bars are long-shadow bars, but their BODY lows = min(open, close)
    # step down far beyond the tolerance band -> not a single support line ->
    # no signal. Shadow tips (Low) are irrelevant to alignment now.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    # open steps down 100 -> 94 (body low spread ~6%); each bar close = open + 1
    # (aligned tops would not matter), low = open - 3 (long lower shadow).
    opens = [100.0, 98.0, 96.0, 94.0]
    for offset, open_px in zip(range(-4, 0), opens):
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = [open_px, open_px + 1.5, open_px - 3.0, open_px + 1.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.015}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_accepts_body_lows_within_tolerance() -> None:
    # Four long-shadow bars whose BODY lows = min(open, close) are not identical
    # but sit within the tolerance band -> one aligned support line -> signal
    # fires, regardless of candle colour and regardless of shadow-tip spread.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    # Body lows cluster near 100 (spread ~0.07, ~0.07% of price). Mix colours:
    # some bars close above open (green), some below (red).
    bars = [
        # open,   high,   low,    close
        [100.00, 101.20, 97.00, 100.80],  # green, body low 100.00
        [100.85, 101.30, 97.20, 100.05],  # red,   body low 100.05
        [99.98, 101.10, 97.10, 100.60],  # green, body low 99.98
        [100.90, 101.40, 97.30, 100.02],  # red,   body low 100.02
    ]
    for offset, ohlc in zip(range(-4, 0), bars):
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = ohlc

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.015}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("qualified_shadow_days") == 4, signal.details
    assert signal.details.get("level_side") == "body_low", signal.details
    assert signal.details.get("level_spread_pct", 1.0) <= 0.015, signal.details


def test_lower_shadow_streak_uses_body_not_range() -> None:
    # Each bar: body = 1.0, lower shadow = 0.6, no upper shadow => range = 1.6.
    # shadow/body = 0.60 (> 0.5, qualifies under the new body-relative rule)
    # shadow/range = 0.375 (< 0.5, would be rejected by the old range rule).
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.0, 99.4, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "allowed_misses": 0}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("qualified_shadow_days") == 4, signal.details
    assert signal.details.get("min_observed_shadow_pct", 0) > 0.5, signal.details


def test_lower_shadow_streak_rejects_shadow_below_body() -> None:
    # Each bar: body = 2.0, lower shadow = 0.5 => shadow/body = 0.25 (< 0.5).
    # Under the old range rule (range = 2.5, shadow/range = 0.20) it also fails,
    # but this pins that a large body with a modest shadow no longer qualifies.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 102.0, 99.5, 102.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "allowed_misses": 0}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_rejects_spinning_tops() -> None:
    # Each bar: body = 0.4, lower shadow = 2.0, upper shadow = 2.0. The lower
    # shadow clears 50% of the body and the body lows align, but upper == lower
    # so it is a spinning top, not a long-lower-leg bar -> must be rejected by
    # the dominance rule (下影 must be > 上影).
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 102.4, 98.0, 100.4]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.015}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_rejects_downtrend() -> None:
    # Four long-lower-shadow bars, but they step steadily DOWN (a down-move,
    # not a consolidation). Each bar's body low aligns with its own shadow, but
    # the body midpoints drift far lower bar-to-bar -> rejected by the sideways
    # rule. This is the "four long lower shadows mid-downtrend" case.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    opens = [100.0, 97.0, 94.0, 91.0]  # midpoints march down ~3/bar
    for offset, open_px in zip(range(-4, 0), opens):
        # small body (open->close +0.4), long lower shadow (2.0), tiny upper (0.1)
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = [open_px, open_px + 0.5, open_px - 2.0, open_px + 0.4]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.10, "sideways_tolerance_pct": 0.02}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_accepts_sideways() -> None:
    # Four long-lower-shadow bars trading sideways: body midpoints all near the
    # same level (drift and spread within tolerance) -> a genuine consolidation
    # support -> signal fires.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    opens = [100.0, 100.1, 99.95, 100.05]  # midpoints hug the same level
    for offset, open_px in zip(range(-4, 0), opens):
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = [open_px, open_px + 0.5, open_px - 2.0, open_px + 0.4]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 1, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.02, "sideways_tolerance_pct": 0.02}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("net_drift_pct", 1.0) <= 0.02, signal.details
    assert signal.details.get("mid_spread_pct", 1.0) <= 0.02, signal.details


def test_shadow_streak_four_hour_explicit_bars() -> None:
    # On 4H data, bars=4 must mean four candles rather than four trading days.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.5, 97.0, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 1,
            "kline_interval": "4h",
            "shadow_streak": {"days": 4, "bars": 4, "min_shadow_pct": 0.5},
        },
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("window_bars") == 4, signal.details
    assert signal.details.get("kline_interval") == "4h", signal.details


def test_shadow_streak_four_hour_days_fallback() -> None:
    # Without bars, four trading days still map to eight 4H candles.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100, 100, 100, 100, 100])
    for idx in frame.index[-8:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.5, 97.0, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 1,
            "kline_interval": "4h",
            "shadow_streak": {"days": 4, "min_shadow_pct": 0.5},
        },
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("window_bars") == 8, signal.details


def test_shadow_streak_rejects_unaligned_tips_when_configured() -> None:
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx, low in zip(frame.index[-4:], [97.0, 96.0, 95.0, 94.0]):
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.5, low, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 1,
            "shadow_streak": {
                "days": 4,
                "min_shadow_pct": 0.5,
                "tip_tolerance_pct": 0.015,
            },
        },
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    assert not signals, [signal.details for signal in signals]


def test_four_upper_shadow_streak() -> None:
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [101.0, 104.0, 99.5, 100.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5}},
        enabled_patterns={PATTERN_FOUR_UPPER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_UPPER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("avg_shadow_pct", 0) > 0.5, signal.details


def test_tradingview_chart_html() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 101.4, 102.0, 103.0]
    frame = make_frame(close)
    frame.loc[frame.index[-4], "Low"] = 96.5
    signals = scan_patterns(
        frame,
        "TEST",
        {
            "lookback_days": 60,
            "confirm_days": 3,
            "two_b": {"consolidation_days": 8, "max_box_range_pct": 0.08, "break_pct": 0.01},
        },
    )
    html = make_tradingview_chart_html(frame, "TEST", signals, "Test Company", days=60, height=420)
    assert "lightweight-charts" in html
    assert "CandlestickSeries" in html
    assert PATTERN_TWO_B_BOTTOM in html


if __name__ == "__main__":
    test_two_b()
    test_two_b_bottom_gap_open_reentry()
    test_two_b_bottom_allows_reentry_new_low()
    test_two_b_four_hour_uses_trading_day_windows()
    test_two_b_bottom_rejects_reentry_without_return_to_box()
    test_two_b_bottom_rejects_gap_far_above_box()
    test_two_b_bottom_rejects_gap_open_with_far_close()
    test_two_b_allows_delayed_reentry_when_configured()
    test_two_b_bottom_rejects_non_bearish_break()
    test_two_b_bottom_rejects_non_bullish_reentry()
    test_two_b_top_gap_open_reentry()
    test_two_b_top_rejects_gap_open_with_far_close()
    test_two_b_rejects_deep_break()
    test_two_b_rejects_strong_box_trend()
    test_head_shoulders_top()
    test_top_fractal_uses_only_high_and_low()
    test_bottom_fractal_ignores_candle_colours()
    test_fractal_requires_strict_high_and_low_ordering()
    test_four_lower_shadow_streak()
    test_four_lower_shadow_streak_rejects_one_miss()
    test_lower_shadow_streak_requires_aligned_body_lows()
    test_lower_shadow_streak_accepts_body_lows_within_tolerance()
    test_lower_shadow_streak_uses_body_not_range()
    test_lower_shadow_streak_rejects_shadow_below_body()
    test_lower_shadow_streak_rejects_spinning_tops()
    test_lower_shadow_streak_rejects_downtrend()
    test_lower_shadow_streak_accepts_sideways()
    test_shadow_streak_four_hour_explicit_bars()
    test_shadow_streak_four_hour_days_fallback()
    test_shadow_streak_rejects_unaligned_tips_when_configured()
    test_four_upper_shadow_streak()
    test_tradingview_chart_html()
    print("smoke tests passed")
