package com.kobewangrui.nasdaqklinescanner;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AdapterView;
import android.widget.BaseAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

public final class MainActivity extends Activity {
    private static final double MIN_MARKET_CAP = 100_000_000_000.0;
    private static final int MAX_SYMBOLS = 350;
    private static final int HISTORY_YEARS = 2;
    private static final int DATA_TIMEOUT_SECONDS = 30;
    private static final int WORKERS = 4;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService scanExecutor = Executors.newSingleThreadExecutor();
    private final Runnable autoRefreshRunnable = new Runnable() {
        @Override
        public void run() {
            if (autoRefreshBox.isChecked()) {
                startScan();
                scheduleAutoRefresh();
            }
        }
    };

    private Button scanButton;
    private CheckBox autoRefreshBox;
    private EditText intervalInput;
    private ProgressBar progressBar;
    private TextView statusText;
    private TextView summaryText;
    private TextView detailText;
    private ListView signalListView;
    private KLineChartView chartView;
    private SignalAdapter signalAdapter;
    private Models.ScanResult currentResult;
    private int selectedIndex = -1;
    private volatile boolean scanning;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildLayout();
        startScan();
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacks(autoRefreshRunnable);
        scanExecutor.shutdownNow();
        super.onDestroy();
    }

    private void buildLayout() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(247, 248, 250));
        root.setPadding(dp(12), dp(10), dp(12), dp(10));

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);

        TextView title = new TextView(this);
        title.setText("美股K线扫描");
        title.setTextColor(Color.rgb(24, 33, 47));
        title.setTextSize(20);
        title.setGravity(Gravity.CENTER_VERTICAL);
        header.addView(title, new LinearLayout.LayoutParams(0, dp(44), 1));

        scanButton = new Button(this);
        scanButton.setText("扫描");
        scanButton.setAllCaps(false);
        scanButton.setOnClickListener(view -> startScan());
        header.addView(scanButton, new LinearLayout.LayoutParams(dp(96), dp(44)));
        root.addView(header);

        LinearLayout controls = new LinearLayout(this);
        controls.setOrientation(LinearLayout.HORIZONTAL);
        controls.setGravity(Gravity.CENTER_VERTICAL);

        autoRefreshBox = new CheckBox(this);
        autoRefreshBox.setText("实时监测");
        autoRefreshBox.setTextSize(14);
        autoRefreshBox.setTextColor(Color.rgb(54, 65, 82));
        autoRefreshBox.setOnCheckedChangeListener((buttonView, isChecked) -> scheduleAutoRefresh());
        controls.addView(autoRefreshBox, new LinearLayout.LayoutParams(0, dp(42), 1));

        TextView intervalLabel = new TextView(this);
        intervalLabel.setText("间隔秒");
        intervalLabel.setTextColor(Color.rgb(86, 96, 112));
        intervalLabel.setGravity(Gravity.CENTER_VERTICAL);
        controls.addView(intervalLabel, new LinearLayout.LayoutParams(dp(58), dp(42)));

        intervalInput = new EditText(this);
        intervalInput.setSingleLine(true);
        intervalInput.setText("300");
        intervalInput.setTextSize(14);
        intervalInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        intervalInput.setSelectAllOnFocus(true);
        controls.addView(intervalInput, new LinearLayout.LayoutParams(dp(80), dp(42)));
        root.addView(controls);

        LinearLayout statusRow = new LinearLayout(this);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.CENTER_VERTICAL);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleSmall);
        progressBar.setVisibility(View.GONE);
        statusRow.addView(progressBar, new LinearLayout.LayoutParams(dp(28), dp(28)));

        statusText = new TextView(this);
        statusText.setText("准备扫描美股股票池");
        statusText.setTextColor(Color.rgb(69, 79, 94));
        statusText.setTextSize(13);
        statusText.setSingleLine(false);
        statusRow.addView(statusText, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        root.addView(statusRow);

        summaryText = new TextView(this);
        summaryText.setTextColor(Color.rgb(24, 33, 47));
        summaryText.setTextSize(14);
        summaryText.setPadding(0, dp(6), 0, dp(6));
        root.addView(summaryText);

        signalAdapter = new SignalAdapter();
        signalListView = new ListView(this);
        signalListView.setDividerHeight(1);
        signalListView.setAdapter(signalAdapter);
        signalListView.setOnItemClickListener(this::onSignalSelected);
        root.addView(signalListView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(205)
        ));

        chartView = new KLineChartView(this);
        LinearLayout.LayoutParams chartParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(370)
        );
        chartParams.topMargin = dp(8);
        root.addView(chartView, chartParams);

        detailText = new TextView(this);
        detailText.setTextColor(Color.rgb(47, 57, 72));
        detailText.setTextSize(13);
        detailText.setPadding(0, dp(8), 0, 0);
        detailText.setSingleLine(false);
        root.addView(detailText, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1
        ));

        setContentView(root);
    }

    private void startScan() {
        if (scanning) {
            return;
        }
        scanning = true;
        scanButton.setEnabled(false);
        progressBar.setVisibility(View.VISIBLE);
        statusText.setText("正在获取美股股票池...");
        detailText.setText("");
        selectedIndex = -1;
        signalAdapter.setSignals(new ArrayList<>());
        chartView.setChart(null, null);

        scanExecutor.submit(() -> {
            try {
                Models.ScanResult result = performScan();
                handler.post(() -> onScanCompleted(result));
            } catch (Exception error) {
                handler.post(() -> onScanFailed(error));
            }
        });
    }

    private Models.ScanResult performScan() throws Exception {
        DataClient client = new DataClient(DATA_TIMEOUT_SECONDS);
        Models.ScanResult result = new Models.ScanResult();
        result.checkedAt = LocalDateTime.now();
        List<Models.StockInfo> universe = client.fetchUniverse(MIN_MARKET_CAP, MAX_SYMBOLS);
        result.universe.addAll(universe);
        for (Models.StockInfo stock : universe) {
            result.stocks.put(stock.symbol, stock);
        }
        publishStatus("股票池 " + universe.size() + " 只，开始抓取日线K线...");

        ExecutorService pool = Executors.newFixedThreadPool(WORKERS);
        CompletionService<Models.StockScan> completion = new ExecutorCompletionService<>(pool);
        int submitted = 0;
        try {
            for (Models.StockInfo stock : universe) {
                submitted++;
                completion.submit(() -> {
                    List<Models.Bar> bars = client.fetchDailyBars(stock.symbol, HISTORY_YEARS);
                    List<Models.PatternSignal> signals = PatternScanner.scan(stock.symbol, bars);
                    return new Models.StockScan(stock, bars, signals);
                });
            }

            int finished = 0;
            for (int i = 0; i < submitted; i++) {
                Future<Models.StockScan> future = completion.take();
                finished++;
                try {
                    Models.StockScan scan = future.get();
                    if (!scan.bars.isEmpty()) {
                        result.histories.put(scan.stock.symbol, scan.bars);
                        result.symbolsWithData++;
                        LocalDate latest = scan.bars.get(scan.bars.size() - 1).date;
                        if (result.latestBarDate == null || latest.isAfter(result.latestBarDate)) {
                            result.latestBarDate = latest;
                        }
                    }
                    result.signals.addAll(scan.signals);
                } catch (ExecutionException error) {
                    result.failedSymbols++;
                }
                publishStatus(String.format(
                        Locale.US,
                        "扫描进度 %d/%d，已发现信号 %d 条",
                        finished,
                        submitted,
                        result.signals.size()
                ));
            }
        } finally {
            pool.shutdownNow();
        }

        result.signals.sort(Comparator.comparingDouble((Models.PatternSignal signal) -> signal.score).reversed());
        return result;
    }

    private void publishStatus(String message) {
        handler.post(() -> statusText.setText(message));
    }

    private void onScanCompleted(Models.ScanResult result) {
        currentResult = result;
        scanning = false;
        scanButton.setEnabled(true);
        progressBar.setVisibility(View.GONE);
        signalAdapter.setSignals(result.signals);
        String checkedAt = result.checkedAt == null
                ? ""
                : result.checkedAt.format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm"));
        summaryText.setText(String.format(
                Locale.US,
                "完成 %s | 股票池 %d | 信号 %d | %s | 失败 %d",
                checkedAt,
                result.universe.size(),
                result.signals.size(),
                result.freshnessText(),
                result.failedSymbols
        ));
        statusText.setText("扫描完成。点击列表信号查看K线。");
        if (!result.signals.isEmpty()) {
            selectedIndex = 0;
            signalAdapter.setSelectedIndex(0);
            showSignal(result.signals.get(0));
        } else {
            detailText.setText("本轮没有筛到符合规则的形态。");
            chartView.setChart(null, null);
        }
        scheduleAutoRefresh();
    }

    private void onScanFailed(Exception error) {
        scanning = false;
        scanButton.setEnabled(true);
        progressBar.setVisibility(View.GONE);
        statusText.setText("扫描失败：" + error.getMessage());
        summaryText.setText("");
        detailText.setText("请确认手机网络可访问 nasdaq.com，然后重新扫描。");
        scheduleAutoRefresh();
    }

    private void onSignalSelected(AdapterView<?> parent, View view, int position, long id) {
        if (currentResult == null || position < 0 || position >= currentResult.signals.size()) {
            return;
        }
        selectedIndex = position;
        signalAdapter.setSelectedIndex(position);
        showSignal(currentResult.signals.get(position));
    }

    private void showSignal(Models.PatternSignal signal) {
        List<Models.Bar> bars = currentResult == null ? null : currentResult.histories.get(signal.symbol);
        chartView.setChart(bars, signal);
        Models.StockInfo stock = currentResult == null ? null : currentResult.stocks.get(signal.symbol);
        String company = stock == null ? "" : stock.name;
        String cap = stock == null ? "" : String.format(Locale.US, "市值 %.1fB | ", stock.marketCapBillion());
        String market = stock == null ? "-" : stock.exchange;
        detailText.setText(signal.symbol + " " + company
                + "\n" + signal.pattern + " | " + signal.status + " | 评分 "
                + String.format(Locale.US, "%.1f", signal.score)
                + "\n" + cap + "市场 " + market
                + " | 最新K线 " + valueText(signal.details.get("latest_bar_date"))
                + " | 最新收盘 " + numberText(signal.details.get("latest_close"))
                + "\n" + detailLine(signal));
    }

    private String detailLine(Models.PatternSignal signal) {
        if (signal.pattern.contains("头肩")) {
            return "左肩 " + valueText(signal.details.get("left_shoulder_date"))
                    + " | 头部 " + valueText(signal.details.get("head_date"))
                    + " | 右肩 " + valueText(signal.details.get("right_shoulder_date"))
                    + " | 颈线 " + numberText(signal.details.get("neckline"));
        }
        if (signal.details.containsKey("streak_start")) {
            return "连续区间 " + valueText(signal.details.get("streak_start"))
                    + " 至 " + valueText(signal.details.get("streak_end"))
                    + " | 满足 " + valueText(signal.details.get("qualified_shadow_days"))
                    + "/" + valueText(signal.details.get("streak_days"))
                    + " | 平均影线 " + percentText(signal.details.get("avg_shadow_pct"))
                    + " | 最低影线 " + percentText(signal.details.get("min_observed_shadow_pct"))
                    + " | 区间涨跌 " + percentText(signal.details.get("streak_return_pct"));
        }
        return "盘整 " + valueText(signal.details.get("box_start"))
                + " 至 " + valueText(signal.details.get("box_end"))
                + " | 区间 " + numberText(signal.details.get("box_low"))
                + " - " + numberText(signal.details.get("box_high"))
                + " | 破位 " + valueText(signal.details.get("break_date"))
                + " | 拉回 " + valueText(signal.details.get("reentry_date"));
    }

    private void scheduleAutoRefresh() {
        handler.removeCallbacks(autoRefreshRunnable);
        if (!autoRefreshBox.isChecked()) {
            return;
        }
        handler.postDelayed(autoRefreshRunnable, refreshIntervalSeconds() * 1000L);
    }

    private int refreshIntervalSeconds() {
        try {
            int value = Integer.parseInt(intervalInput.getText().toString().trim());
            return Math.max(60, value);
        } catch (Exception ignored) {
            return 300;
        }
    }

    private String valueText(Object value) {
        return value == null ? "-" : String.valueOf(value);
    }

    private String numberText(Object value) {
        if (value instanceof Number) {
            return String.format(Locale.US, "%.2f", ((Number) value).doubleValue());
        }
        return valueText(value);
    }

    private String percentText(Object value) {
        if (value instanceof Number) {
            return String.format(Locale.US, "%.1f%%", ((Number) value).doubleValue() * 100.0);
        }
        return valueText(value);
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private final class SignalAdapter extends BaseAdapter {
        private final List<Models.PatternSignal> signals = new ArrayList<>();
        private int selected = -1;

        void setSignals(List<Models.PatternSignal> newSignals) {
            signals.clear();
            if (newSignals != null) {
                signals.addAll(newSignals);
            }
            selected = selectedIndex;
            notifyDataSetChanged();
        }

        void setSelectedIndex(int index) {
            selected = index;
            notifyDataSetChanged();
        }

        @Override
        public int getCount() {
            return signals.size();
        }

        @Override
        public Models.PatternSignal getItem(int position) {
            return signals.get(position);
        }

        @Override
        public long getItemId(int position) {
            return position;
        }

        @Override
        public View getView(int position, View convertView, ViewGroup parent) {
            LinearLayout item = convertView instanceof LinearLayout
                    ? (LinearLayout) convertView
                    : createItemView();
            Models.PatternSignal signal = getItem(position);
            TextView primary = (TextView) item.getChildAt(0);
            TextView secondary = (TextView) item.getChildAt(1);
            Models.StockInfo stock = currentResult == null ? null : currentResult.stocks.get(signal.symbol);
            String cap = stock == null ? "" : String.format(Locale.US, " | %.1fB", stock.marketCapBillion());
            String market = stock == null ? "-" : stock.exchange;
            primary.setText(signal.symbol + "  " + signal.pattern + "  "
                    + String.format(Locale.US, "%.1f", signal.score));
            primary.setTextColor(signal.bullish() ? Color.rgb(174, 45, 45) : Color.rgb(24, 113, 72));
            secondary.setText(market + " | " + signal.status + cap + " | " + valueText(signal.details.get("latest_bar_date")));
            item.setBackgroundColor(position == selected ? Color.rgb(232, 238, 247) : Color.WHITE);
            return item;
        }

        private LinearLayout createItemView() {
            LinearLayout item = new LinearLayout(MainActivity.this);
            item.setOrientation(LinearLayout.VERTICAL);
            item.setPadding(dp(10), dp(8), dp(10), dp(8));

            TextView primary = new TextView(MainActivity.this);
            primary.setTextSize(15);
            primary.setSingleLine(true);
            item.addView(primary);

            TextView secondary = new TextView(MainActivity.this);
            secondary.setTextSize(12);
            secondary.setTextColor(Color.rgb(91, 101, 118));
            secondary.setSingleLine(true);
            item.addView(secondary);
            return item;
        }
    }
}
