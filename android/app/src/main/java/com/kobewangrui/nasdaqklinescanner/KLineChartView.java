package com.kobewangrui.nasdaqklinescanner;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.util.AttributeSet;
import android.view.View;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class KLineChartView extends View {
    private static final int VISIBLE_DAYS = 300;

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dashedPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final List<Models.Bar> bars = new ArrayList<>();
    private Models.PatternSignal signal;

    public KLineChartView(Context context) {
        super(context);
        init();
    }

    public KLineChartView(Context context, AttributeSet attrs) {
        super(context, attrs);
        init();
    }

    void setChart(List<Models.Bar> newBars, Models.PatternSignal newSignal) {
        bars.clear();
        if (newBars != null) {
            bars.addAll(newBars);
        }
        signal = newSignal;
        invalidate();
    }

    private void init() {
        setBackgroundColor(Color.WHITE);
        textPaint.setColor(Color.rgb(72, 81, 96));
        textPaint.setTextSize(dp(11));
        dashedPaint.setStyle(Paint.Style.STROKE);
        dashedPaint.setStrokeWidth(dp(1));
        dashedPaint.setPathEffect(new DashPathEffect(new float[]{dp(5), dp(4)}, 0));
    }

    @Override
    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
        int desiredHeight = dp(430);
        int width = MeasureSpec.getSize(widthMeasureSpec);
        int heightMode = MeasureSpec.getMode(heightMeasureSpec);
        int heightSize = MeasureSpec.getSize(heightMeasureSpec);
        int height = heightMode == MeasureSpec.EXACTLY ? heightSize : desiredHeight;
        setMeasuredDimension(width, Math.max(dp(280), height));
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (bars.isEmpty()) {
            drawEmpty(canvas, "选择一条信号后显示K线图");
            return;
        }

        int width = getWidth();
        int height = getHeight();
        float left = dp(52);
        float top = dp(18);
        float right = width - dp(10);
        float bottom = height - dp(42);
        if (right <= left || bottom <= top) {
            return;
        }

        int start = Math.max(0, bars.size() - VISIBLE_DAYS);
        List<Models.Bar> visible = bars.subList(start, bars.size());
        double[] ma200 = computeMa200(bars);
        Range range = findRange(visible, ma200, start);
        if (range.invalid()) {
            drawEmpty(canvas, "K线数据不可用");
            return;
        }

        drawGrid(canvas, left, top, right, bottom, range);
        drawCandles(canvas, visible, left, top, right, bottom, range);
        drawMa200(canvas, visible, ma200, start, left, top, right, bottom, range);
        drawSignal(canvas, visible, left, top, right, bottom, range);
        drawFrame(canvas, left, top, right, bottom);
        drawDates(canvas, visible, left, right, bottom);
    }

    private void drawEmpty(Canvas canvas, String message) {
        paint.setColor(Color.rgb(110, 120, 135));
        paint.setTextSize(dp(14));
        paint.setTextAlign(Paint.Align.CENTER);
        canvas.drawText(message, getWidth() / 2f, getHeight() / 2f, paint);
        paint.setTextAlign(Paint.Align.LEFT);
    }

    private void drawGrid(Canvas canvas, float left, float top, float right, float bottom, Range range) {
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(dp(1));
        paint.setColor(Color.rgb(229, 233, 239));
        textPaint.setTextAlign(Paint.Align.RIGHT);
        for (int i = 0; i <= 4; i++) {
            float y = top + (bottom - top) * i / 4f;
            canvas.drawLine(left, y, right, y, paint);
            double value = range.max - (range.max - range.min) * i / 4.0;
            canvas.drawText(String.format(Locale.US, "%.2f", value), left - dp(5), y + dp(4), textPaint);
        }
        textPaint.setTextAlign(Paint.Align.LEFT);
    }

    private void drawFrame(Canvas canvas, float left, float top, float right, float bottom) {
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(dp(1));
        paint.setColor(Color.rgb(210, 216, 226));
        canvas.drawRect(left, top, right, bottom, paint);
    }

    private void drawCandles(Canvas canvas, List<Models.Bar> visible, float left, float top, float right, float bottom, Range range) {
        int count = visible.size();
        float chartWidth = right - left;
        float step = chartWidth / Math.max(1, count);
        float candleWidth = Math.max(dp(2), Math.min(dp(9), step * 0.58f));

        for (int i = 0; i < count; i++) {
            Models.Bar bar = visible.get(i);
            float x = left + step * (i + 0.5f);
            float yHigh = y(bar.high, top, bottom, range);
            float yLow = y(bar.low, top, bottom, range);
            float yOpen = y(bar.open, top, bottom, range);
            float yClose = y(bar.close, top, bottom, range);
            boolean up = bar.close >= bar.open;
            int color = up ? Color.rgb(205, 62, 62) : Color.rgb(35, 139, 82);

            paint.setColor(color);
            paint.setStrokeWidth(dp(1));
            paint.setStyle(Paint.Style.STROKE);
            canvas.drawLine(x, yHigh, x, yLow, paint);

            paint.setStyle(up ? Paint.Style.STROKE : Paint.Style.FILL);
            RectF body = new RectF(
                    x - candleWidth / 2f,
                    Math.min(yOpen, yClose),
                    x + candleWidth / 2f,
                    Math.max(yOpen, yClose)
            );
            if (body.height() < dp(1)) {
                body.bottom = body.top + dp(1);
            }
            canvas.drawRect(body, paint);
        }
    }

    private void drawMa200(
            Canvas canvas,
            List<Models.Bar> visible,
            double[] ma200,
            int start,
            float left,
            float top,
            float right,
            float bottom,
            Range range
    ) {
        Path path = new Path();
        boolean started = false;
        float step = (right - left) / Math.max(1, visible.size());
        for (int i = 0; i < visible.size(); i++) {
            double value = ma200[start + i];
            if (Double.isNaN(value)) {
                continue;
            }
            float x = left + step * (i + 0.5f);
            float y = y(value, top, bottom, range);
            if (!started) {
                path.moveTo(x, y);
                started = true;
            } else {
                path.lineTo(x, y);
            }
        }
        if (started) {
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(dp(2));
            paint.setColor(Color.rgb(32, 104, 224));
            canvas.drawPath(path, paint);
            paint.setStyle(Paint.Style.FILL);
            paint.setTextSize(dp(12));
            canvas.drawText("MA200", right - dp(54), top + dp(16), paint);
        }
    }

    private void drawSignal(Canvas canvas, List<Models.Bar> visible, float left, float top, float right, float bottom, Range range) {
        if (signal == null) {
            return;
        }
        int color = signal.bullish() ? Color.rgb(196, 55, 55) : Color.rgb(30, 122, 76);
        dashedPaint.setColor(color);
        paint.setColor(color);
        paint.setStyle(Paint.Style.FILL);
        paint.setTextSize(dp(10));

        if (signal.pattern.contains("头肩")) {
            drawShoulders(canvas, visible, left, top, right, bottom, range, color);
        } else if (signal.pattern.contains("2B")) {
            drawTwoB(canvas, visible, left, top, right, bottom, range, color);
        } else if (signal.details.containsKey("streak_start")) {
            drawShadowStreak(canvas, visible, left, top, right, bottom, range, color);
        }
    }

    private void drawShoulders(
            Canvas canvas,
            List<Models.Bar> visible,
            float left,
            float top,
            float right,
            float bottom,
            Range range,
            int color
    ) {
        drawPivot(canvas, visible, "left_shoulder_date", "left_shoulder_price", "LS", left, top, right, bottom, range, color);
        drawPivot(canvas, visible, "head_date", "head_price", "H", left, top, right, bottom, range, color);
        drawPivot(canvas, visible, "right_shoulder_date", "right_shoulder_price", "RS", left, top, right, bottom, range, color);
        drawPivot(canvas, visible, "neck1_date", "neck1_price", "N1", left, top, right, bottom, range, Color.rgb(80, 95, 115));
        drawPivot(canvas, visible, "neck2_date", "neck2_price", "N2", left, top, right, bottom, range, Color.rgb(80, 95, 115));

        Double neckline = number("neckline");
        if (neckline != null) {
            float y = y(neckline, top, bottom, range);
            canvas.drawLine(left, y, right, y, dashedPaint);
            paint.setStyle(Paint.Style.FILL);
            paint.setTextSize(dp(10));
            paint.setColor(Color.rgb(80, 95, 115));
            canvas.drawText("颈线", left + dp(6), y - dp(5), paint);
        }
    }

    private void drawPivot(
            Canvas canvas,
            List<Models.Bar> visible,
            String dateKey,
            String priceKey,
            String label,
            float left,
            float top,
            float right,
            float bottom,
            Range range,
            int color
    ) {
        LocalDate date = date(dateKey);
        Double priceValue = number(priceKey);
        if (date == null || priceValue == null) {
            return;
        }
        Float x = xForDate(visible, date, left, right);
        if (x == null) {
            return;
        }
        float py = y(priceValue, top, bottom, range);
        paint.setColor(color);
        paint.setStyle(Paint.Style.FILL);
        canvas.drawCircle(x, py, dp(4), paint);
        canvas.drawText(label, x + dp(4), py - dp(5), paint);
    }

    private void drawTwoB(
            Canvas canvas,
            List<Models.Bar> visible,
            float left,
            float top,
            float right,
            float bottom,
            Range range,
            int color
    ) {
        LocalDate boxStart = date("box_start");
        LocalDate boxEnd = date("box_end");
        LocalDate breakDate = date("break_date");
        LocalDate reentryDate = date("reentry_date");
        Double boxLow = number("box_low");
        Double boxHigh = number("box_high");
        if (boxStart == null || boxEnd == null || boxLow == null || boxHigh == null) {
            return;
        }

        Float boxLeft = xForDate(visible, boxStart, left, right);
        Float boxRight = xForDate(visible, boxEnd, left, right);
        if (boxLeft != null && boxRight != null) {
            float yHigh = y(boxHigh, top, bottom, range);
            float yLow = y(boxLow, top, bottom, range);
            RectF box = new RectF(
                    Math.min(boxLeft, boxRight) - dp(4),
                    yHigh,
                    Math.max(boxLeft, boxRight) + dp(4),
                    yLow
            );
            dashedPaint.setColor(color);
            canvas.drawRect(box, dashedPaint);
            paint.setStyle(Paint.Style.FILL);
            paint.setTextSize(dp(10));
            paint.setColor(color);
            canvas.drawText("盘整区间", box.left + dp(4), box.top - dp(4), paint);
        }

        drawDateMarker(canvas, visible, breakDate, "破", left, top, right, bottom, range, color);
        drawDateMarker(canvas, visible, reentryDate, "回", left, top, right, bottom, range, color);
    }

    private void drawShadowStreak(
            Canvas canvas,
            List<Models.Bar> visible,
            float left,
            float top,
            float right,
            float bottom,
            Range range,
            int color
    ) {
        LocalDate streakStart = date("streak_start");
        LocalDate streakEnd = date("streak_end");
        drawDateMarker(canvas, visible, streakStart, "起", left, top, right, bottom, range, color);
        drawDateMarker(canvas, visible, streakEnd, signal.bullish() ? "下影" : "上影", left, top, right, bottom, range, color);
    }

    private void drawDateMarker(
            Canvas canvas,
            List<Models.Bar> visible,
            LocalDate date,
            String label,
            float left,
            float top,
            float right,
            float bottom,
            Range range,
            int color
    ) {
        if (date == null) {
            return;
        }
        Float x = xForDate(visible, date, left, right);
        if (x == null) {
            return;
        }
        Models.Bar bar = barForDate(visible, date);
        if (bar == null) {
            return;
        }
        float y = y(signal.bullish() ? bar.low : bar.high, top, bottom, range);
        paint.setColor(color);
        paint.setStyle(Paint.Style.FILL);
        canvas.drawCircle(x, y, dp(4), paint);
        canvas.drawText(label, x + dp(4), y - dp(5), paint);
    }

    private void drawDates(Canvas canvas, List<Models.Bar> visible, float left, float right, float bottom) {
        if (visible.isEmpty()) {
            return;
        }
        textPaint.setTextAlign(Paint.Align.LEFT);
        canvas.drawText(visible.get(0).date.toString(), left, bottom + dp(24), textPaint);
        textPaint.setTextAlign(Paint.Align.RIGHT);
        canvas.drawText(visible.get(visible.size() - 1).date.toString(), right, bottom + dp(24), textPaint);
        textPaint.setTextAlign(Paint.Align.LEFT);
    }

    private double[] computeMa200(List<Models.Bar> allBars) {
        double[] result = new double[allBars.size()];
        double rolling = 0.0;
        for (int i = 0; i < allBars.size(); i++) {
            rolling += allBars.get(i).close;
            if (i >= 200) {
                rolling -= allBars.get(i - 200).close;
            }
            result[i] = i >= 199 ? rolling / 200.0 : Double.NaN;
        }
        return result;
    }

    private Range findRange(List<Models.Bar> visible, double[] ma200, int start) {
        Range range = new Range();
        for (int i = 0; i < visible.size(); i++) {
            Models.Bar bar = visible.get(i);
            range.include(bar.high);
            range.include(bar.low);
            double ma = ma200[start + i];
            if (!Double.isNaN(ma)) {
                range.include(ma);
            }
        }
        Double neckline = number("neckline");
        if (neckline != null) {
            range.include(neckline);
        }
        Double boxLow = number("box_low");
        Double boxHigh = number("box_high");
        if (boxLow != null) {
            range.include(boxLow);
        }
        if (boxHigh != null) {
            range.include(boxHigh);
        }
        range.pad();
        return range;
    }

    private float y(double value, float top, float bottom, Range range) {
        double pct = (range.max - value) / (range.max - range.min);
        return (float) (top + (bottom - top) * pct);
    }

    private Float xForDate(List<Models.Bar> visible, LocalDate date, float left, float right) {
        int count = visible.size();
        float step = (right - left) / Math.max(1, count);
        for (int i = 0; i < count; i++) {
            if (visible.get(i).date.equals(date)) {
                return left + step * (i + 0.5f);
            }
        }
        return null;
    }

    private Models.Bar barForDate(List<Models.Bar> visible, LocalDate date) {
        for (Models.Bar bar : visible) {
            if (bar.date.equals(date)) {
                return bar;
            }
        }
        return null;
    }

    private LocalDate date(String key) {
        if (signal == null) {
            return null;
        }
        Object value = signal.details.get(key);
        if (value instanceof LocalDate) {
            return (LocalDate) value;
        }
        if (value instanceof String) {
            try {
                return LocalDate.parse((String) value);
            } catch (Exception ignored) {
                return null;
            }
        }
        return null;
    }

    private Double number(String key) {
        if (signal == null) {
            return null;
        }
        Object value = signal.details.get(key);
        if (value instanceof Number) {
            return ((Number) value).doubleValue();
        }
        if (value instanceof String) {
            try {
                return Double.parseDouble((String) value);
            } catch (Exception ignored) {
                return null;
            }
        }
        return null;
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private static final class Range {
        double min = Double.POSITIVE_INFINITY;
        double max = Double.NEGATIVE_INFINITY;

        void include(double value) {
            if (Double.isNaN(value) || Double.isInfinite(value)) {
                return;
            }
            min = Math.min(min, value);
            max = Math.max(max, value);
        }

        void pad() {
            if (invalid()) {
                return;
            }
            double padding = (max - min) * 0.08;
            if (padding <= 0) {
                padding = Math.max(1.0, max * 0.02);
            }
            min -= padding;
            max += padding;
        }

        boolean invalid() {
            return Double.isInfinite(min) || Double.isInfinite(max) || max <= min;
        }
    }
}
