from __future__ import annotations

import json
from html import escape
from typing import Any, Iterable

import pandas as pd

from .patterns import (
    PATTERN_BOTTOM_FRACTAL,
    PATTERN_FOUR_LOWER_SHADOW,
    PATTERN_FOUR_UPPER_SHADOW,
    PATTERN_HEAD_SHOULDERS_BOTTOM,
    PATTERN_HEAD_SHOULDERS_TOP,
    PATTERN_TWO_B_BOTTOM,
    PATTERN_TWO_B_TOP,
    PATTERN_TOP_FRACTAL,
    PatternSignal,
)


TRADINGVIEW_LIGHTWEIGHT_CHARTS_URL = (
    "https://unpkg.com/lightweight-charts@5/dist/lightweight-charts.standalone.production.js"
)
UP_COLOR = "#d64b4b"
DOWN_COLOR = "#1f8f5a"
BLUE = "#2563eb"
PURPLE = "#7c3aed"
GRID = "#e7ebf1"
TEXT = "#2f3a4a"


def _is_intraday_index(index: pd.Index) -> bool:
    timestamps = pd.to_datetime(index)
    return bool((timestamps.time != pd.Timestamp("00:00").time()).any())


def _time_key(value: object, intraday: bool) -> str | int | None:
    if value is None:
        return None
    try:
        timestamp = pd.to_datetime(value)
    except Exception:
        return None
    if intraday:
        return int(timestamp.timestamp())
    return timestamp.date().isoformat()


def _number(value: object) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(parsed):
        return None
    return parsed


def _json_payload(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _visible_frame(frame: pd.DataFrame, days: int) -> pd.DataFrame:
    clean = frame.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if clean.empty:
        return clean

    clean.index = pd.to_datetime(clean.index)
    clean = clean.sort_index()
    clean["MA200"] = clean["Close"].rolling(200).mean()
    return clean.tail(days)


def _market_data(chart_frame: pd.DataFrame) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], bool]:
    candles: list[dict[str, Any]] = []
    volume: list[dict[str, Any]] = []
    ma200: list[dict[str, Any]] = []
    intraday = _is_intraday_index(chart_frame.index)

    for date, row in chart_frame.iterrows():
        time_key = _time_key(date, intraday)
        if time_key is None:
            continue
        open_price = float(row["Open"])
        high_price = float(row["High"])
        low_price = float(row["Low"])
        close_price = float(row["Close"])
        up = close_price >= open_price
        volume_value = _number(row.get("Volume")) or 0.0

        candles.append(
            {
                "time": time_key,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
            }
        )
        volume.append(
            {
                "time": time_key,
                "value": volume_value,
                "color": UP_COLOR if up else DOWN_COLOR,
            }
        )

        ma_value = _number(row.get("MA200"))
        if ma_value is not None:
            ma200.append({"time": time_key, "value": ma_value})

    return candles, volume, ma200, intraday


def _add_marker(
    markers: list[dict[str, Any]],
    visible_times: set[str | int],
    time_key: str | int | None,
    position: str,
    color: str,
    shape: str,
    text: str,
) -> None:
    if time_key is None or time_key not in visible_times:
        return
    markers.append(
        {
            "time": time_key,
            "position": position,
            "color": color,
            "shape": shape,
            "text": text,
        }
    )


def _signal_markers(signals: Iterable[PatternSignal], visible_times: set[str | int], intraday: bool) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []

    for signal in signals:
        details = signal.details
        if signal.pattern in {PATTERN_TOP_FRACTAL, PATTERN_BOTTOM_FRACTAL}:
            bullish = signal.direction == "bullish"
            color = UP_COLOR if bullish else DOWN_COLOR
            position = "belowBar" if bullish else "aboveBar"
            shape = "arrowUp" if bullish else "arrowDown"
            text = "底分型" if bullish else "顶分型"
            _add_marker(
                markers,
                visible_times,
                _time_key(details.get("fractal_date"), intraday),
                position,
                color,
                shape,
                text,
            )
            continue

        if signal.pattern in {PATTERN_TWO_B_BOTTOM, PATTERN_TWO_B_TOP}:
            bullish = signal.direction == "bullish"
            color = UP_COLOR if bullish else DOWN_COLOR
            position = "belowBar" if bullish else "aboveBar"
            shape = "arrowUp" if bullish else "arrowDown"
            break_text = "跌破" if bullish else "突破"

            _add_marker(markers, visible_times, _time_key(details.get("break_date"), intraday), position, color, shape, break_text)
            _add_marker(markers, visible_times, _time_key(details.get("reentry_date"), intraday), position, color, "circle", "拉回")
            continue

        if signal.pattern in {PATTERN_HEAD_SHOULDERS_BOTTOM, PATTERN_HEAD_SHOULDERS_TOP}:
            bullish = signal.direction == "bullish"
            color = PURPLE if bullish else DOWN_COLOR
            position = "belowBar" if bullish else "aboveBar"
            _add_marker(markers, visible_times, _time_key(details.get("left_shoulder_date"), intraday), position, color, "circle", "左肩")
            _add_marker(markers, visible_times, _time_key(details.get("head_date"), intraday), position, color, "circle", "头部")
            _add_marker(markers, visible_times, _time_key(details.get("right_shoulder_date"), intraday), position, color, "circle", "右肩")
            continue

        if signal.pattern in {PATTERN_FOUR_LOWER_SHADOW, PATTERN_FOUR_UPPER_SHADOW}:
            bullish = signal.direction == "bullish"
            color = UP_COLOR if bullish else DOWN_COLOR
            position = "belowBar" if bullish else "aboveBar"
            shape = "arrowUp" if bullish else "arrowDown"
            end_text = "下影" if bullish else "上影"
            _add_marker(markers, visible_times, _time_key(details.get("streak_start"), intraday), position, color, "circle", "起")
            _add_marker(markers, visible_times, _time_key(details.get("streak_end"), intraday), position, color, shape, end_text)

    return sorted(markers, key=lambda item: item["time"])


def _line_segment(
    lines: list[dict[str, Any]],
    visible_times: set[str | int],
    start: str | int | None,
    end: str | int | None,
    value: float | None,
    color: str,
    title: str,
) -> None:
    if start is None or end is None or value is None:
        return
    if start not in visible_times or end not in visible_times:
        return
    lines.append(
        {
            "title": title,
            "color": color,
            "data": [{"time": start, "value": value}, {"time": end, "value": value}],
        }
    )


def _signal_lines(signals: Iterable[PatternSignal], visible_times: set[str | int], latest_time: str | int, intraday: bool) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []

    for signal in signals:
        details = signal.details
        if signal.pattern in {PATTERN_TWO_B_BOTTOM, PATTERN_TWO_B_TOP}:
            color = UP_COLOR if signal.direction == "bullish" else DOWN_COLOR
            start = _time_key(details.get("box_start"), intraday)
            end = _time_key(details.get("reentry_date") or details.get("box_end"), intraday)
            _line_segment(lines, visible_times, start, end, _number(details.get("box_high")), color, "2B箱顶")
            _line_segment(lines, visible_times, start, end, _number(details.get("box_low")), color, "2B箱底")
            continue

        if signal.pattern in {PATTERN_HEAD_SHOULDERS_BOTTOM, PATTERN_HEAD_SHOULDERS_TOP}:
            color = PURPLE if signal.direction == "bullish" else DOWN_COLOR
            start = _time_key(details.get("left_shoulder_date"), intraday)
            _line_segment(lines, visible_times, start, latest_time, _number(details.get("neckline")), color, "颈线")

    return lines


def _subtitle(signals: Iterable[PatternSignal], timeframe_label: str) -> str:
    first = next(iter(signals), None)
    if first is None:
        return f"{timeframe_label}K线"
    return f"{first.pattern} | {first.status} | 评分 {first.score:.1f}"


def make_tradingview_chart_html(
    frame: pd.DataFrame,
    symbol: str,
    signals: Iterable[PatternSignal] | None = None,
    company_name: str = "",
    days: int = 220,
    height: int = 720,
) -> str:
    chart_frame = _visible_frame(frame, days)
    if chart_frame.empty:
        return "<div style='height:360px;display:flex;align-items:center;justify-content:center;color:#667085;'>没有可用K线数据。</div>"

    signal_list = list(signals or [])
    candles, volume, ma200, intraday = _market_data(chart_frame)
    visible_times = {item["time"] for item in candles}
    latest_time = candles[-1]["time"]
    payload = {
        "candles": candles,
        "volume": volume,
        "ma200": ma200,
        "markers": _signal_markers(signal_list, visible_times, intraday),
        "lines": _signal_lines(signal_list, visible_times, latest_time, intraday),
        "meta": {
            "height": max(360, int(height)),
            "intraday": intraday,
        },
    }
    timeframe_label = "4小时" if intraday else "日线"
    title = f"{symbol} {timeframe_label}K线" if not company_name else f"{symbol} - {company_name}"
    subtitle = _subtitle(signal_list, timeframe_label)
    data_json = _json_payload(payload)
    chart_height = max(360, int(height))

    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    html, body {{
      height: 100%;
      margin: 0;
      overflow: hidden;
      background: #ffffff;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    .chart-wrap {{
      position: relative;
      width: 100%;
      height: {chart_height}px;
      min-height: 360px;
      border: 1px solid #e5e7eb;
      border-radius: 6px;
      background: #ffffff;
      overflow: hidden;
    }}
    #chart {{
      position: absolute;
      inset: 0;
    }}
    .chart-title {{
      position: absolute;
      z-index: 2;
      top: 10px;
      left: 12px;
      max-width: calc(100% - 24px);
      padding: 7px 9px;
      border-radius: 6px;
      background: rgba(255, 255, 255, 0.88);
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
      color: {TEXT};
      pointer-events: none;
    }}
    .chart-title strong {{
      display: block;
      font-size: 13px;
      line-height: 18px;
      font-weight: 650;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .chart-title span {{
      display: block;
      margin-top: 1px;
      font-size: 12px;
      line-height: 16px;
      color: #667085;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    #fallback {{
      display: none;
      position: absolute;
      inset: 0;
      align-items: center;
      justify-content: center;
      color: #667085;
      font-size: 14px;
      background: #ffffff;
      z-index: 3;
    }}
    .tv-attribution {{
      position: absolute;
      right: 8px;
      bottom: 4px;
      z-index: 2;
      color: #667085;
      font-size: 10px;
      line-height: 14px;
      text-decoration: none;
      background: rgba(255, 255, 255, 0.75);
      border-radius: 4px;
      padding: 1px 4px;
    }}
  </style>
</head>
<body>
  <div class="chart-wrap">
    <div class="chart-title">
      <strong>{escape(title)}</strong>
      <span>{escape(subtitle)}</span>
    </div>
    <div id="chart"></div>
    <a class="tv-attribution" href="https://www.tradingview.com/" target="_blank" rel="noopener">TradingView</a>
    <div id="fallback">TradingView 图表加载失败。</div>
  </div>
  <script src="{TRADINGVIEW_LIGHTWEIGHT_CHARTS_URL}"></script>
  <script>
    const payload = {data_json};
    const container = document.getElementById("chart");
    const fallback = document.getElementById("fallback");

    function showFallback(message) {{
      fallback.textContent = message;
      fallback.style.display = "flex";
    }}

    function addSeries(chart, kind, options) {{
      if (chart.addSeries && window.LightweightCharts[kind]) {{
        return chart.addSeries(window.LightweightCharts[kind], options);
      }}
      const legacy = {{
        CandlestickSeries: "addCandlestickSeries",
        HistogramSeries: "addHistogramSeries",
        LineSeries: "addLineSeries",
      }}[kind];
      return chart[legacy](options);
    }}

    if (!window.LightweightCharts) {{
      showFallback("TradingView 图表库加载失败。");
    }} else {{
      const chart = window.LightweightCharts.createChart(container, {{
        width: container.clientWidth,
        height: container.clientHeight || payload.meta.height,
        autoSize: true,
        layout: {{
          background: {{ type: "solid", color: "#ffffff" }},
          textColor: "{TEXT}",
          fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif",
        }},
        grid: {{
          vertLines: {{ color: "{GRID}" }},
          horzLines: {{ color: "{GRID}" }},
        }},
        rightPriceScale: {{
          borderVisible: false,
          scaleMargins: {{ top: 0.08, bottom: 0.28 }},
        }},
        timeScale: {{
          borderVisible: false,
          rightOffset: 6,
          barSpacing: 7,
          timeVisible: payload.meta.intraday,
          secondsVisible: false,
        }},
        crosshair: {{
          mode: 0,
        }},
        localization: {{
          locale: "zh-CN",
        }},
      }});

      const candleSeries = addSeries(chart, "CandlestickSeries", {{
        upColor: "{UP_COLOR}",
        downColor: "{DOWN_COLOR}",
        borderUpColor: "{UP_COLOR}",
        borderDownColor: "{DOWN_COLOR}",
        wickUpColor: "{UP_COLOR}",
        wickDownColor: "{DOWN_COLOR}",
      }});
      candleSeries.setData(payload.candles);

      if (payload.ma200.length) {{
        const maSeries = addSeries(chart, "LineSeries", {{
          color: "{BLUE}",
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
          title: "MA200",
        }});
        maSeries.setData(payload.ma200);
      }}

      const dashed = window.LightweightCharts.LineStyle
        ? window.LightweightCharts.LineStyle.Dashed
        : 2;
      payload.lines.forEach((line) => {{
        const lineSeries = addSeries(chart, "LineSeries", {{
          color: line.color,
          lineWidth: 1,
          lineStyle: dashed,
          priceLineVisible: false,
          lastValueVisible: false,
          title: line.title,
        }});
        lineSeries.setData(line.data);
      }});

      const volumeSeries = addSeries(chart, "HistogramSeries", {{
        priceFormat: {{ type: "volume" }},
        priceScaleId: "",
        priceLineVisible: false,
        lastValueVisible: false,
      }});
      volumeSeries.setData(payload.volume);
      chart.priceScale("").applyOptions({{
        scaleMargins: {{ top: 0.78, bottom: 0 }},
      }});

      if (window.LightweightCharts.createSeriesMarkers) {{
        window.LightweightCharts.createSeriesMarkers(candleSeries, payload.markers);
      }} else if (candleSeries.setMarkers) {{
        candleSeries.setMarkers(payload.markers);
      }}

      chart.timeScale().fitContent();
    }}
  </script>
</body>
</html>"""
