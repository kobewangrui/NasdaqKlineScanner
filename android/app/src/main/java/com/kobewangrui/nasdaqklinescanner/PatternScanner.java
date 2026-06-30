package com.kobewangrui.nasdaqklinescanner;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

final class PatternScanner {
    private static final int LOOKBACK_DAYS = 180;
    private static final int PIVOT_WINDOW = 3;
    private static final int CONFIRM_DAYS = 25;
    private static final double BREAKOUT_BUFFER = 0.01;
    private static final double MIN_REBOUND = 0.04;

    private static final double HS_MAX_SHOULDER_DIFF = 0.12;
    private static final double HS_MAX_NECKLINE_DIFF = 0.12;
    private static final double HS_MIN_HEAD_DEPTH = 0.06;
    private static final double HS_MIN_PATTERN_DEPTH = 0.10;

    private static final int TWO_B_CONSOLIDATION_DAYS = 8;
    private static final double TWO_B_MAX_BOX_RANGE = 0.08;
    private static final double TWO_B_BREAK_PCT = 0.01;
    private static final double TWO_B_REENTRY_BUFFER = 0.002;
    private static final boolean TWO_B_REQUIRE_CLOSE_OUTSIDE = false;

    private PatternScanner() {
    }

    static List<Models.PatternSignal> scan(String symbol, List<Models.Bar> bars) {
        List<Models.PatternSignal> signals = new ArrayList<>();
        List<Models.Bar> recent = recentBars(bars, LOOKBACK_DAYS);
        if (recent.isEmpty()) {
            return signals;
        }

        Models.PatternSignal bottom = detectInverseHeadShoulders(symbol, recent);
        if (bottom != null) {
            signals.add(bottom);
        }
        Models.PatternSignal top = detectHeadShouldersTop(symbol, recent);
        if (top != null) {
            signals.add(top);
        }
        signals.addAll(detectTwoB(symbol, recent));

        LocalDate latest = recent.get(recent.size() - 1).date;
        for (Models.PatternSignal signal : signals) {
            signal.details.put("latest_bar_date", latest);
        }
        signals.sort((left, right) -> Double.compare(right.score, left.score));
        return signals;
    }

    private static Models.PatternSignal detectInverseHeadShoulders(String symbol, List<Models.Bar> recent) {
        if (recent.size() < 80) {
            return null;
        }
        List<Models.Pivot> pivots = findPivots(recent, PIVOT_WINDOW);
        Models.PatternSignal best = null;

        for (int start = 0; start <= pivots.size() - 5; start++) {
            List<Models.Pivot> seq = pivots.subList(start, start + 5);
            if (!kinds(seq, "low", "high", "low", "high", "low")) {
                continue;
            }
            Models.Pivot leftShoulder = seq.get(0);
            Models.Pivot neck1 = seq.get(1);
            Models.Pivot head = seq.get(2);
            Models.Pivot neck2 = seq.get(3);
            Models.Pivot rightShoulder = seq.get(4);

            double shoulderDiff = pctDiff(leftShoulder.price, rightShoulder.price);
            double necklineDiff = pctDiff(neck1.price, neck2.price);
            if (shoulderDiff > HS_MAX_SHOULDER_DIFF || necklineDiff > HS_MAX_NECKLINE_DIFF) {
                continue;
            }

            double shoulderFloor = Math.min(leftShoulder.price, rightShoulder.price);
            if (head.price >= shoulderFloor * (1.0 - HS_MIN_HEAD_DEPTH)) {
                continue;
            }

            double neckline = (neck1.price + neck2.price) / 2.0;
            double patternDepth = (neckline - head.price) / neckline;
            if (patternDepth < HS_MIN_PATTERN_DEPTH) {
                continue;
            }

            double latestClose = recent.get(recent.size() - 1).close;
            double breakoutLevel = neckline * (1.0 + BREAKOUT_BUFFER);
            int breakoutIndex = -1;
            for (int i = rightShoulder.index + 1; i < recent.size(); i++) {
                if (recent.get(i).close >= breakoutLevel) {
                    breakoutIndex = i;
                    break;
                }
            }

            boolean breakoutRecent = breakoutIndex >= 0 && (recent.size() - breakoutIndex) <= CONFIRM_DAYS;
            boolean active = latestClose >= rightShoulder.price * (1.0 + MIN_REBOUND / 2.0)
                    && latestClose >= neckline * 0.88;
            if (!breakoutRecent && !active) {
                continue;
            }

            double recencyBonus = Math.max(0.0, 18.0 - (recent.size() - rightShoulder.index) * 0.35);
            double score = 38.0 + patternDepth * 170.0;
            score += (HS_MAX_SHOULDER_DIFF - shoulderDiff) * 90.0;
            score += (HS_MAX_NECKLINE_DIFF - necklineDiff) * 70.0;
            score += recencyBonus;
            if (breakoutRecent) {
                score += 16.0;
            }

            Models.PatternSignal signal = new Models.PatternSignal(
                    symbol,
                    "头肩底",
                    "bullish",
                    breakoutRecent ? "突破颈线" : "右肩反弹中",
                    clamp(score),
                    recent.get(recent.size() - 1).date
            );
            putShoulderDetails(signal.details, leftShoulder, neck1, head, neck2, rightShoulder, neckline, latestClose);
            if (breakoutIndex >= 0) {
                signal.details.put("breakout_date", recent.get(breakoutIndex).date);
            }
            if (best == null || signal.score > best.score) {
                best = signal;
            }
        }
        return best;
    }

    private static Models.PatternSignal detectHeadShouldersTop(String symbol, List<Models.Bar> recent) {
        if (recent.size() < 80) {
            return null;
        }
        List<Models.Pivot> pivots = findPivots(recent, PIVOT_WINDOW);
        Models.PatternSignal best = null;

        for (int start = 0; start <= pivots.size() - 5; start++) {
            List<Models.Pivot> seq = pivots.subList(start, start + 5);
            if (!kinds(seq, "high", "low", "high", "low", "high")) {
                continue;
            }
            Models.Pivot leftShoulder = seq.get(0);
            Models.Pivot neck1 = seq.get(1);
            Models.Pivot head = seq.get(2);
            Models.Pivot neck2 = seq.get(3);
            Models.Pivot rightShoulder = seq.get(4);

            double shoulderDiff = pctDiff(leftShoulder.price, rightShoulder.price);
            double necklineDiff = pctDiff(neck1.price, neck2.price);
            if (shoulderDiff > HS_MAX_SHOULDER_DIFF || necklineDiff > HS_MAX_NECKLINE_DIFF) {
                continue;
            }

            double shoulderCeiling = Math.max(leftShoulder.price, rightShoulder.price);
            if (head.price <= shoulderCeiling * (1.0 + HS_MIN_HEAD_DEPTH)) {
                continue;
            }

            double neckline = (neck1.price + neck2.price) / 2.0;
            double patternDepth = (head.price - neckline) / head.price;
            if (patternDepth < HS_MIN_PATTERN_DEPTH) {
                continue;
            }

            double latestClose = recent.get(recent.size() - 1).close;
            double breakdownLevel = neckline * (1.0 - BREAKOUT_BUFFER);
            int breakdownIndex = -1;
            for (int i = rightShoulder.index + 1; i < recent.size(); i++) {
                if (recent.get(i).close <= breakdownLevel) {
                    breakdownIndex = i;
                    break;
                }
            }

            boolean breakdownRecent = breakdownIndex >= 0 && (recent.size() - breakdownIndex) <= CONFIRM_DAYS;
            boolean active = latestClose <= rightShoulder.price * (1.0 - MIN_REBOUND / 2.0)
                    && latestClose <= neckline * 1.12;
            if (!breakdownRecent && !active) {
                continue;
            }

            double recencyBonus = Math.max(0.0, 18.0 - (recent.size() - rightShoulder.index) * 0.35);
            double score = 38.0 + patternDepth * 170.0;
            score += (HS_MAX_SHOULDER_DIFF - shoulderDiff) * 90.0;
            score += (HS_MAX_NECKLINE_DIFF - necklineDiff) * 70.0;
            score += recencyBonus;
            if (breakdownRecent) {
                score += 16.0;
            }

            Models.PatternSignal signal = new Models.PatternSignal(
                    symbol,
                    "头肩顶",
                    "bearish",
                    breakdownRecent ? "跌破颈线" : "右肩回落中",
                    clamp(score),
                    recent.get(recent.size() - 1).date
            );
            putShoulderDetails(signal.details, leftShoulder, neck1, head, neck2, rightShoulder, neckline, latestClose);
            if (breakdownIndex >= 0) {
                signal.details.put("breakdown_date", recent.get(breakdownIndex).date);
            }
            if (best == null || signal.score > best.score) {
                best = signal;
            }
        }
        return best;
    }

    private static List<Models.PatternSignal> detectTwoB(String symbol, List<Models.Bar> recent) {
        List<Models.PatternSignal> signals = new ArrayList<>();
        if (recent.size() < TWO_B_CONSOLIDATION_DAYS + 3) {
            return signals;
        }

        Models.PatternSignal bestBottom = null;
        Models.PatternSignal bestTop = null;
        int firstBreak = Math.max(TWO_B_CONSOLIDATION_DAYS, recent.size() - CONFIRM_DAYS - 1);

        for (int breakIndex = firstBreak; breakIndex < recent.size() - 1; breakIndex++) {
            List<Models.Bar> box = recent.subList(breakIndex - TWO_B_CONSOLIDATION_DAYS, breakIndex);
            Models.Bar breakBar = recent.get(breakIndex);
            Models.Bar reentryBar = recent.get(breakIndex + 1);

            double boxHigh = maxHigh(box);
            double boxLow = minLow(box);
            double reference = box.get(box.size() - 1).close;
            if (reference <= 0) {
                continue;
            }
            double boxRangePct = (boxHigh - boxLow) / reference;
            if (boxRangePct <= 0 || boxRangePct > TWO_B_MAX_BOX_RANGE) {
                continue;
            }

            double latestClose = recent.get(recent.size() - 1).close;
            double recencyBonus = Math.max(0.0, 12.0 - (recent.size() - breakIndex) * 0.6);

            boolean brokeDown = breakBar.low <= boxLow * (1.0 - TWO_B_BREAK_PCT);
            boolean closedDown = breakBar.close < boxLow * (1.0 - TWO_B_REENTRY_BUFFER);
            boolean reenteredUp = reentryBar.close >= boxLow * (1.0 + TWO_B_REENTRY_BUFFER);
            boolean reentryNotFarAbove = reentryBar.close <= boxHigh * 1.04;
            if (brokeDown && (closedDown || !TWO_B_REQUIRE_CLOSE_OUTSIDE) && reenteredUp && reentryNotFarAbove) {
                double breakStrength = (boxLow - breakBar.low) / boxLow;
                double reentryStrength = (reentryBar.close - boxLow) / Math.max(boxHigh - boxLow, 1e-9);
                double score = 50.0 + (TWO_B_MAX_BOX_RANGE - boxRangePct) * 140.0
                        + breakStrength * 500.0
                        + reentryStrength * 16.0
                        + recencyBonus;
                Models.PatternSignal signal = new Models.PatternSignal(
                        symbol,
                        "2B底部假跌破",
                        "bullish",
                        "跌破后拉回区间",
                        clamp(score),
                        recent.get(recent.size() - 1).date
                );
                putTwoBDetails(signal.details, box, boxLow, boxHigh, breakBar, reentryBar, latestClose);
                signal.details.put("break_low", breakBar.low);
                if (bestBottom == null || signal.score > bestBottom.score) {
                    bestBottom = signal;
                }
            }

            boolean brokeUp = breakBar.high >= boxHigh * (1.0 + TWO_B_BREAK_PCT);
            boolean closedUp = breakBar.close > boxHigh * (1.0 + TWO_B_REENTRY_BUFFER);
            boolean reenteredDown = reentryBar.close <= boxHigh * (1.0 - TWO_B_REENTRY_BUFFER);
            boolean reentryNotFarBelow = reentryBar.close >= boxLow * 0.96;
            if (brokeUp && (closedUp || !TWO_B_REQUIRE_CLOSE_OUTSIDE) && reenteredDown && reentryNotFarBelow) {
                double breakStrength = (breakBar.high - boxHigh) / boxHigh;
                double reentryStrength = (boxHigh - reentryBar.close) / Math.max(boxHigh - boxLow, 1e-9);
                double score = 50.0 + (TWO_B_MAX_BOX_RANGE - boxRangePct) * 140.0
                        + breakStrength * 500.0
                        + reentryStrength * 16.0
                        + recencyBonus;
                Models.PatternSignal signal = new Models.PatternSignal(
                        symbol,
                        "2B顶部假突破",
                        "bearish",
                        "突破后跌回区间",
                        clamp(score),
                        recent.get(recent.size() - 1).date
                );
                putTwoBDetails(signal.details, box, boxLow, boxHigh, breakBar, reentryBar, latestClose);
                signal.details.put("break_high", breakBar.high);
                if (bestTop == null || signal.score > bestTop.score) {
                    bestTop = signal;
                }
            }
        }

        if (bestBottom != null) {
            signals.add(bestBottom);
        }
        if (bestTop != null) {
            signals.add(bestTop);
        }
        signals.sort((left, right) -> Double.compare(right.score, left.score));
        return signals;
    }

    private static List<Models.Bar> recentBars(List<Models.Bar> bars, int lookbackDays) {
        List<Models.Bar> clean = new ArrayList<>();
        for (Models.Bar bar : bars) {
            if (bar != null
                    && valid(bar.open)
                    && valid(bar.high)
                    && valid(bar.low)
                    && valid(bar.close)) {
                clean.add(bar);
            }
        }
        clean.sort(Comparator.comparing(bar -> bar.date));
        if (clean.size() <= lookbackDays) {
            return clean;
        }
        return new ArrayList<>(clean.subList(clean.size() - lookbackDays, clean.size()));
    }

    private static List<Models.Pivot> findPivots(List<Models.Bar> bars, int window) {
        if (bars.size() < window * 2 + 3) {
            return new ArrayList<>();
        }
        List<Models.Pivot> raw = new ArrayList<>();
        for (int index = window; index < bars.size() - window; index++) {
            double low = bars.get(index).low;
            double high = bars.get(index).high;
            boolean lowest = true;
            boolean highest = true;
            for (int j = index - window; j <= index + window; j++) {
                if (j == index) {
                    continue;
                }
                if (low >= bars.get(j).low) {
                    lowest = false;
                }
                if (high <= bars.get(j).high) {
                    highest = false;
                }
            }
            if (lowest) {
                raw.add(new Models.Pivot(index, bars.get(index).date, "low", low));
            }
            if (highest) {
                raw.add(new Models.Pivot(index, bars.get(index).date, "high", high));
            }
        }
        raw.sort((left, right) -> {
            if (left.index != right.index) {
                return Integer.compare(left.index, right.index);
            }
            return "low".equals(left.kind) ? -1 : 1;
        });
        return compressPivots(raw);
    }

    private static List<Models.Pivot> compressPivots(List<Models.Pivot> pivots) {
        List<Models.Pivot> compressed = new ArrayList<>();
        for (Models.Pivot pivot : pivots) {
            if (compressed.isEmpty() || !compressed.get(compressed.size() - 1).kind.equals(pivot.kind)) {
                compressed.add(pivot);
                continue;
            }

            Models.Pivot previous = compressed.get(compressed.size() - 1);
            boolean replace = "low".equals(pivot.kind)
                    ? pivot.price < previous.price
                    : pivot.price > previous.price;
            if (replace) {
                compressed.set(compressed.size() - 1, pivot);
            }
        }
        return compressed;
    }

    private static boolean kinds(List<Models.Pivot> pivots, String... expected) {
        if (pivots.size() != expected.length) {
            return false;
        }
        for (int i = 0; i < expected.length; i++) {
            if (!expected[i].equals(pivots.get(i).kind)) {
                return false;
            }
        }
        return true;
    }

    private static void putShoulderDetails(
            Map<String, Object> details,
            Models.Pivot leftShoulder,
            Models.Pivot neck1,
            Models.Pivot head,
            Models.Pivot neck2,
            Models.Pivot rightShoulder,
            double neckline,
            double latestClose
    ) {
        details.put("left_shoulder_date", leftShoulder.date);
        details.put("left_shoulder_price", leftShoulder.price);
        details.put("neck1_date", neck1.date);
        details.put("neck1_price", neck1.price);
        details.put("head_date", head.date);
        details.put("head_price", head.price);
        details.put("neck2_date", neck2.date);
        details.put("neck2_price", neck2.price);
        details.put("right_shoulder_date", rightShoulder.date);
        details.put("right_shoulder_price", rightShoulder.price);
        details.put("neckline", neckline);
        details.put("latest_close", latestClose);
    }

    private static void putTwoBDetails(
            Map<String, Object> details,
            List<Models.Bar> box,
            double boxLow,
            double boxHigh,
            Models.Bar breakBar,
            Models.Bar reentryBar,
            double latestClose
    ) {
        details.put("box_start", box.get(0).date);
        details.put("box_end", box.get(box.size() - 1).date);
        details.put("box_low", boxLow);
        details.put("box_high", boxHigh);
        details.put("break_date", breakBar.date);
        details.put("reentry_date", reentryBar.date);
        details.put("reentry_close", reentryBar.close);
        details.put("latest_close", latestClose);
    }

    private static double minLow(List<Models.Bar> bars) {
        double low = Double.POSITIVE_INFINITY;
        for (Models.Bar bar : bars) {
            low = Math.min(low, bar.low);
        }
        return low;
    }

    private static double maxHigh(List<Models.Bar> bars) {
        double high = Double.NEGATIVE_INFINITY;
        for (Models.Bar bar : bars) {
            high = Math.max(high, bar.high);
        }
        return high;
    }

    private static boolean valid(double value) {
        return !Double.isNaN(value) && !Double.isInfinite(value) && value > 0;
    }

    private static double pctDiff(double left, double right) {
        double base = Math.min(Math.abs(left), Math.abs(right));
        if (base == 0) {
            return Double.POSITIVE_INFINITY;
        }
        return Math.abs(left - right) / base;
    }

    private static double clamp(double value) {
        return Math.max(0.0, Math.min(100.0, value));
    }
}
