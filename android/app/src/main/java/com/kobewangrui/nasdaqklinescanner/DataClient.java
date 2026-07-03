package com.kobewangrui.nasdaqklinescanner;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

final class DataClient {
    private static final String NASDAQ_SCREENER_URL = "https://api.nasdaq.com/api/screener/stocks";
    private static final String NASDAQ_HISTORY_URL = "https://api.nasdaq.com/api/quote/%s/historical";
    private static final DateTimeFormatter HISTORY_DATE = DateTimeFormatter.ofPattern("MM/dd/yyyy", Locale.US);
    private static final Pattern NUMBER_CHARS = Pattern.compile("[^0-9.\\-]");

    private final int timeoutMillis;

    DataClient(int timeoutSeconds) {
        this.timeoutMillis = Math.max(5, timeoutSeconds) * 1000;
    }

    List<Models.StockInfo> fetchUniverse(double minMarketCap, int maxSymbols) throws Exception {
        String url = NASDAQ_SCREENER_URL
                + "?tableonly=true&limit=10000&offset=0&exchange=NASDAQ&download=true";
        JSONObject payload = new JSONObject(get(url, "https://www.nasdaq.com/market-activity/stocks/screener"));
        JSONArray rows = payload.optJSONObject("data") == null
                ? new JSONArray()
                : payload.optJSONObject("data").optJSONArray("rows");
        if (rows == null) {
            rows = new JSONArray();
        }

        List<Models.StockInfo> universe = new ArrayList<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null) {
                continue;
            }

            String symbol = row.optString("symbol", "").trim();
            String name = firstNonBlank(row.optString("name", ""), row.optString("securityName", "")).trim();
            double marketCap = parseNumber(row.optString("marketCap", row.optString("marketcap", "")));
            String country = row.optString("country", "").trim();
            String sector = row.optString("sector", "").trim();
            String industry = row.optString("industry", "").trim();
            String exchange = row.optString("exchange", "NASDAQ").trim();

            if (marketCap < minMarketCap) {
                continue;
            }
            if (!looksLikeCommonEquity(symbol, name)) {
                continue;
            }

            Models.StockInfo stock = new Models.StockInfo(symbol, name, marketCap, country, sector, industry, exchange);
            if (isChinaRelated(stock)) {
                continue;
            }
            universe.add(stock);
        }

        universe.sort((left, right) -> Double.compare(right.marketCap, left.marketCap));
        if (maxSymbols > 0 && universe.size() > maxSymbols) {
            return new ArrayList<>(universe.subList(0, maxSymbols));
        }
        return universe;
    }

    List<Models.Bar> fetchDailyBars(String symbol, int years) throws Exception {
        LocalDate today = LocalDate.now();
        LocalDate start = today.minusYears(Math.max(1, years));
        String cleanSymbol = symbol.replace("-", ".").toUpperCase(Locale.US);
        String url = String.format(Locale.US, NASDAQ_HISTORY_URL, cleanSymbol)
                + "?assetclass=stocks"
                + "&fromdate=" + start
                + "&todate=" + today
                + "&limit=9999";
        String referer = "https://www.nasdaq.com/market-activity/stocks/"
                + cleanSymbol.toLowerCase(Locale.US)
                + "/historical";
        JSONObject payload = new JSONObject(get(url, referer));
        JSONObject data = payload.optJSONObject("data");
        JSONObject tradesTable = data == null ? null : data.optJSONObject("tradesTable");
        JSONArray rows = tradesTable == null ? null : tradesTable.optJSONArray("rows");
        if (rows == null) {
            return Collections.emptyList();
        }

        List<Models.Bar> bars = new ArrayList<>();
        Set<LocalDate> seen = new HashSet<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null) {
                continue;
            }
            LocalDate date = parseHistoryDate(row.optString("date", ""));
            if (date == null || seen.contains(date)) {
                continue;
            }
            double open = parseNumber(row.optString("open", ""));
            double high = parseNumber(row.optString("high", ""));
            double low = parseNumber(row.optString("low", ""));
            double close = parseNumber(row.optString("close", ""));
            double volume = parseNumber(row.optString("volume", ""));
            if (!validPrice(open) || !validPrice(high) || !validPrice(low) || !validPrice(close)) {
                continue;
            }
            seen.add(date);
            bars.add(new Models.Bar(date, open, high, low, close, volume));
        }

        bars.sort(Comparator.comparing(bar -> bar.date));
        return bars;
    }

    private String get(String url, String referer) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(timeoutMillis);
        connection.setReadTimeout(timeoutMillis);
        connection.setRequestMethod("GET");
        connection.setRequestProperty(
                "User-Agent",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        + "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
        );
        connection.setRequestProperty("Accept", "application/json, text/plain, */*");
        connection.setRequestProperty("Origin", "https://www.nasdaq.com");
        connection.setRequestProperty("Referer", referer);

        int code = connection.getResponseCode();
        InputStream stream = code >= 200 && code < 300
                ? connection.getInputStream()
                : connection.getErrorStream();
        String body = readAll(stream);
        connection.disconnect();
        if (code < 200 || code >= 300) {
            throw new IOException("NASDAQ request failed: HTTP " + code + " " + body);
        }
        return body;
    }

    private static String readAll(InputStream stream) throws IOException {
        if (stream == null) {
            return "";
        }
        StringBuilder builder = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                builder.append(line);
            }
        }
        return builder.toString();
    }

    static double parseNumber(String value) {
        if (value == null) {
            return Double.NaN;
        }
        String text = value.trim();
        if (text.isEmpty() || "N/A".equalsIgnoreCase(text) || "--".equals(text)) {
            return Double.NaN;
        }

        double multiplier = 1.0;
        char last = text.charAt(text.length() - 1);
        if (last == 'K' || last == 'k') {
            multiplier = 1_000.0;
            text = text.substring(0, text.length() - 1);
        } else if (last == 'M' || last == 'm') {
            multiplier = 1_000_000.0;
            text = text.substring(0, text.length() - 1);
        } else if (last == 'B' || last == 'b') {
            multiplier = 1_000_000_000.0;
            text = text.substring(0, text.length() - 1);
        } else if (last == 'T' || last == 't') {
            multiplier = 1_000_000_000_000.0;
            text = text.substring(0, text.length() - 1);
        }

        String number = NUMBER_CHARS.matcher(text).replaceAll("");
        if (number.isEmpty() || "-".equals(number) || ".".equals(number)) {
            return Double.NaN;
        }
        try {
            return Double.parseDouble(number) * multiplier;
        } catch (NumberFormatException ignored) {
            return Double.NaN;
        }
    }

    private static boolean validPrice(double value) {
        return !Double.isNaN(value) && !Double.isInfinite(value) && value > 0;
    }

    private static LocalDate parseHistoryDate(String text) {
        try {
            return LocalDate.parse(text, HISTORY_DATE);
        } catch (Exception ignored) {
            return null;
        }
    }

    private static String firstNonBlank(String first, String second) {
        return first == null || first.trim().isEmpty() ? second : first;
    }

    private static boolean looksLikeCommonEquity(String symbol, String name) {
        if (symbol == null || symbol.trim().isEmpty()) {
            return false;
        }
        if (symbol.contains("^") || symbol.contains("/") || symbol.contains("$")) {
            return false;
        }
        String lowered = name == null ? "" : name.toLowerCase(Locale.US);
        String[] excluded = {
                "warrant", "rights", "unit", "preferred", "preference",
                "note due", "notes due", "bond", "etf", "etn", "fund"
        };
        for (String term : excluded) {
            if (lowered.contains(term)) {
                return false;
            }
        }
        return true;
    }

    private static boolean isChinaRelated(Models.StockInfo stock) {
        String country = stock.country == null ? "" : stock.country.toLowerCase(Locale.US);
        String[] excludedCountries = {"china", "hong kong", "macau"};
        for (String item : excludedCountries) {
            if (country.contains(item)) {
                return true;
            }
        }

        String name = stock.name == null ? "" : stock.name.toLowerCase(Locale.US);
        String[] keywords = {
                "china", "chinese", "beijing", "shanghai", "shenzhen", "guangzhou",
                "hangzhou", "baidu", "alibaba", "jd.com", "bilibili", "netease",
                "pdd", "trip.com", "futu", "tencent", "weibo", "nio", "xpeng",
                "li auto", "zto", "yum china", "iqiyi", "tal education", "new oriental"
        };
        for (String keyword : keywords) {
            if (name.contains(keyword)) {
                return true;
            }
        }
        return false;
    }
}
