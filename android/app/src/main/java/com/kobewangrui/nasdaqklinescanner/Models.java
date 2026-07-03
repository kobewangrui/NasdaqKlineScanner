package com.kobewangrui.nasdaqklinescanner;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

final class Models {
    private Models() {
    }

    static final class StockInfo {
        final String symbol;
        final String name;
        final double marketCap;
        final String country;
        final String sector;
        final String industry;
        final String exchange;

        StockInfo(
                String symbol,
                String name,
                double marketCap,
                String country,
                String sector,
                String industry,
                String exchange
        ) {
            this.symbol = symbol;
            this.name = name;
            this.marketCap = marketCap;
            this.country = country;
            this.sector = sector;
            this.industry = industry;
            this.exchange = exchange == null || exchange.trim().isEmpty() ? "NASDAQ" : exchange.trim().toUpperCase();
        }

        double marketCapBillion() {
            return marketCap / 1_000_000_000.0;
        }
    }

    static final class Bar {
        final LocalDate date;
        final double open;
        final double high;
        final double low;
        final double close;
        final double volume;

        Bar(LocalDate date, double open, double high, double low, double close, double volume) {
            this.date = date;
            this.open = open;
            this.high = high;
            this.low = low;
            this.close = close;
            this.volume = volume;
        }
    }

    static final class Pivot {
        final int index;
        final LocalDate date;
        final String kind;
        final double price;

        Pivot(int index, LocalDate date, String kind, double price) {
            this.index = index;
            this.date = date;
            this.kind = kind;
            this.price = price;
        }
    }

    static final class PatternSignal {
        final String symbol;
        final String pattern;
        final String direction;
        final String status;
        final double score;
        final LocalDate detectedAt;
        final Map<String, Object> details = new HashMap<>();

        PatternSignal(String symbol, String pattern, String direction, String status, double score, LocalDate detectedAt) {
            this.symbol = symbol;
            this.pattern = pattern;
            this.direction = direction;
            this.status = status;
            this.score = score;
            this.detectedAt = detectedAt;
        }

        boolean bullish() {
            return "bullish".equals(direction);
        }
    }

    static final class StockScan {
        final StockInfo stock;
        final List<Bar> bars;
        final List<PatternSignal> signals;

        StockScan(StockInfo stock, List<Bar> bars, List<PatternSignal> signals) {
            this.stock = stock;
            this.bars = bars;
            this.signals = signals;
        }
    }

    static final class ScanResult {
        final List<StockInfo> universe = new ArrayList<>();
        final Map<String, StockInfo> stocks = new HashMap<>();
        final Map<String, List<Bar>> histories = new HashMap<>();
        final List<PatternSignal> signals = new ArrayList<>();
        LocalDate latestBarDate;
        LocalDateTime checkedAt;
        int symbolsWithData;
        int failedSymbols;

        String freshnessText() {
            if (latestBarDate == null) {
                return "未获得K线数据";
            }
            return "最新K线 " + latestBarDate + "，有数据股票 " + symbolsWithData + " 只";
        }
    }
}
