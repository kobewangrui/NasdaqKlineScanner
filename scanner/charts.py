from __future__ import annotations

from typing import Iterable

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .patterns import PATTERN_TWO_B_BOTTOM, PATTERN_TWO_B_TOP, PatternSignal


def _date(value: object) -> pd.Timestamp | None:
    if value is None:
        return None
    try:
        return pd.to_datetime(value)
    except Exception:
        return None


def _add_level(fig: go.Figure, x0: object, x1: object, y: float, color: str, label: str) -> None:
    fig.add_shape(
        type="line",
        x0=x0,
        x1=x1,
        y0=y,
        y1=y,
        line={"color": color, "width": 1.4, "dash": "dash"},
        row=1,
        col=1,
    )
    fig.add_annotation(
        x=x1,
        y=y,
        text=label,
        showarrow=False,
        xanchor="left",
        font={"size": 11, "color": color},
        row=1,
        col=1,
    )


def _add_points(fig: go.Figure, xs: list[object], ys: list[float], text: list[str], color: str) -> None:
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=ys,
            mode="lines+markers+text",
            text=text,
            textposition="top center",
            marker={"size": 9, "color": color},
            line={"color": color, "width": 1.3},
            name="形态关键点",
        ),
        row=1,
        col=1,
    )


def _annotate_signal(fig: go.Figure, signal: PatternSignal, last_date: object) -> None:
    details = signal.details
    if signal.pattern in {"头肩底", "头肩顶"}:
        keys = [
            ("left_shoulder_date", "left_shoulder_price", "左肩"),
            ("neck1_date", "neck1_price", "颈1"),
            ("head_date", "head_price", "头"),
            ("neck2_date", "neck2_price", "颈2"),
            ("right_shoulder_date", "right_shoulder_price", "右肩"),
        ]
        xs: list[object] = []
        ys: list[float] = []
        labels: list[str] = []
        for date_key, price_key, label in keys:
            date = _date(details.get(date_key))
            price = details.get(price_key)
            if date is not None and price is not None:
                xs.append(date)
                ys.append(float(price))
                labels.append(label)
        if len(xs) == len(keys):
            color = "#7c3aed" if signal.pattern == "头肩底" else "#dc2626"
            _add_points(fig, xs, ys, labels, color)
            _add_level(fig, xs[0], last_date, float(details["neckline"]), color, f"{signal.pattern}颈线")

    elif signal.pattern in {PATTERN_TWO_B_BOTTOM, PATTERN_TWO_B_TOP}:
        box_start = _date(details.get("box_start"))
        box_end = _date(details.get("reentry_date") or details.get("box_end"))
        break_date = _date(details.get("break_date"))
        reentry_date = _date(details.get("reentry_date"))
        box_low = details.get("box_low")
        box_high = details.get("box_high")
        if None in {box_start, box_end, break_date, reentry_date} or box_low is None or box_high is None:
            return

        color = "#2563eb" if signal.direction == "bullish" else "#dc2626"
        fig.add_shape(
            type="rect",
            x0=box_start,
            x1=box_end,
            y0=float(box_low),
            y1=float(box_high),
            fillcolor=color,
            opacity=0.10,
            line={"color": color, "width": 1.1, "dash": "dot"},
            row=1,
            col=1,
        )
        marker_price = details.get("break_low") if signal.direction == "bullish" else details.get("break_high")
        if marker_price is not None:
            _add_points(
                fig,
                [break_date, reentry_date],
                [float(marker_price), float(details["reentry_close"])],
                ["突破", "拉回"],
                color,
            )
        _add_level(fig, box_start, box_end, float(box_high), color, "2B箱顶")
        _add_level(fig, box_start, box_end, float(box_low), color, "2B箱底")


def make_kline_chart(
    frame: pd.DataFrame,
    symbol: str,
    signals: Iterable[PatternSignal] | None = None,
    company_name: str = "",
    days: int = 220,
    height: int = 720,
) -> go.Figure:
    chart_frame = frame.dropna(subset=["Open", "High", "Low", "Close"]).tail(days).copy()
    chart_frame["MA200"] = chart_frame["Close"].rolling(200).mean()
    up = chart_frame["Close"] >= chart_frame["Open"]
    volume_colors = ["#16a34a" if flag else "#dc2626" for flag in up]

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=[0.76, 0.24],
    )
    fig.add_trace(
        go.Candlestick(
            x=chart_frame.index,
            open=chart_frame["Open"],
            high=chart_frame["High"],
            low=chart_frame["Low"],
            close=chart_frame["Close"],
            increasing={"line": {"color": "#16a34a"}, "fillcolor": "#16a34a"},
            decreasing={"line": {"color": "#dc2626"}, "fillcolor": "#dc2626"},
            name="K线",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=chart_frame.index,
            y=chart_frame["MA200"],
            name="MA200",
            line={"color": "#2563eb", "width": 1.4},
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(x=chart_frame.index, y=chart_frame["Volume"], marker={"color": volume_colors}, name="成交量"),
        row=2,
        col=1,
    )

    last_date = chart_frame.index[-1] if not chart_frame.empty else None
    for signal in signals or []:
        _annotate_signal(fig, signal, last_date)

    title = f"{symbol} 日线K线"
    if company_name:
        title = f"{symbol} - {company_name}"

    fig.update_layout(
        title=title,
        template="plotly_white",
        height=height,
        margin={"l": 40, "r": 30, "t": 60, "b": 30},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "right", "x": 1},
        hovermode="x unified",
        xaxis_rangeslider_visible=False,
    )
    fig.update_yaxes(title_text="价格", row=1, col=1)
    fig.update_yaxes(title_text="成交量", row=2, col=1)
    return fig
