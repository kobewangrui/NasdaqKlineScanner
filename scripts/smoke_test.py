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
    frame.loc[reentry_idx, "Open"] = 101.0
    frame.loc[reentry_idx, "Low"] = 100.5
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
    # in the window breaks the whole formation.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    for idx in frame.index[-4:]:
        frame.loc[idx, ["Open", "High", "Low", "Close"]] = [100.0, 101.5, 97.0, 101.0]
    # Third-from-last bar has almost no lower shadow -> disqualifies the streak.
    frame.loc[frame.index[-2], ["Open", "High", "Low", "Close"]] = [100.0, 101.0, 99.8, 100.5]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_requires_aligned_lows() -> None:
    # All four bars are long-shadow bars, but their lows step down far beyond
    # the tolerance band -> not a single support line -> no signal.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    stepped_lows = [97.0, 95.0, 93.0, 91.0]
    for offset, low in zip(range(-4, 0), stepped_lows):
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = [100.0, 101.5, low, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.015}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is None, signal.details if signal else None


def test_lower_shadow_streak_accepts_lows_within_tolerance() -> None:
    # Four long-shadow bars whose lows are not identical but sit within the
    # tolerance band -> counts as one aligned support line -> signal fires.
    frame = make_frame([100, 101, 102, 101, 100, 99, 100, 100, 100, 100])
    close_lows = [99.40, 99.42, 99.38, 99.44]  # spread ~0.06 (~0.06% of price)
    for offset, low in zip(range(-4, 0), close_lows):
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = [100.0, 101.0, low, 101.0]

    signals = scan_patterns(
        frame,
        "TEST",
        {"lookback_days": 60, "confirm_days": 3, "shadow_streak": {"days": 4, "min_shadow_pct": 0.5, "level_tolerance_pct": 0.015}},
        enabled_patterns={PATTERN_FOUR_LOWER_SHADOW},
    )
    signal = next((item for item in signals if item.pattern == PATTERN_FOUR_LOWER_SHADOW), None)
    assert signal is not None, [item.pattern for item in signals]
    assert signal.details.get("qualified_shadow_days") == 4, signal.details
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
    test_two_b_bottom_rejects_non_bearish_break()
    test_two_b_bottom_rejects_non_bullish_reentry()
    test_two_b_top_gap_open_reentry()
    test_head_shoulders_top()
    test_top_fractal_uses_only_high_and_low()
    test_bottom_fractal_ignores_candle_colours()
    test_fractal_requires_strict_high_and_low_ordering()
    test_four_lower_shadow_streak()
    test_four_lower_shadow_streak_rejects_one_miss()
    test_lower_shadow_streak_requires_aligned_lows()
    test_lower_shadow_streak_accepts_lows_within_tolerance()
    test_lower_shadow_streak_uses_body_not_range()
    test_lower_shadow_streak_rejects_shadow_below_body()
    test_four_upper_shadow_streak()
    test_tradingview_chart_html()
    print("smoke tests passed")
