from __future__ import annotations

import numpy as np
import pandas as pd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.charts import make_tradingview_chart_html
from scanner.patterns import PATTERN_HEAD_SHOULDERS_TOP, PATTERN_TWO_B_BOTTOM, scan_patterns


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
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 100.7, 102.0, 103.0]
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


def test_tradingview_chart_html() -> None:
    close = [100, 101, 100.5, 101.2, 100.9, 100.6, 101, 100.8, 98.2, 100.7, 102.0, 103.0]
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
    test_head_shoulders_top()
    test_tradingview_chart_html()
    print("smoke tests passed")
