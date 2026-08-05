# 美股K线形态扫描系统

这是一个面向 Windows 桌面使用的美股 K 线形态扫描工具。系统会获取 NASDAQ、NYSE、AMEX 普通股股票池，支持日线与 4 小时 K 线筛选，再扫描以下形态：

- 顶分型：连续 3 根 K 线中，中间 K 线的绝对最高点、绝对最低点都严格高于左右两根
- 底分型：连续 3 根 K 线中，中间 K 线的绝对最高点、绝对最低点都严格低于左右两根
- 头肩底
- 头肩顶
- 2B 底部假突破：小盘整后第一根大阴线跌破箱体并收在箱体下方，第二根大阳线或缺口高开反包第一根阴线实体，并重新回到箱体区间
- 2B 顶部假突破：小盘整后一根 K 线快速突破，下一根 K 线跌回盘整区间
- 连续下影/上影：默认最近连续 4 根 K 线每一根都满足：①影线长度超过实体（|收盘-开盘|）的阈值倍数（默认 50%）；②下影线大于上影线（下影主导，排除上下影都长的陀螺线，上影形态则要求上影大于下影，倍数可调）；且这 4 根 K 线的实体低点（下影取 min(开盘,收盘)）或实体高点（上影取 max(开盘,收盘)，不区分阴阳线）在容差范围内几乎持平，形成同一条支撑/压力线；同时这 4 根必须处于横向盘整（实体中枢的整体波动与首尾净漂移都在容差内），排除下跌/上涨途中顺带拖出的连续影线。说明该价位买盘/卖盘强烈。根数、影线占实体比例、允许不满足根数、对齐容差、下影/上影主导倍数、横向盘整容差均可在侧栏调整

顶底分型只比较 `High` 和 `Low`，不使用开盘价、收盘价或 K 线阴阳颜色；最高点或最低点相等时不成立。

默认只扫描 2B 底部假突破，并且只保留最近 1 到 3 个交易日内完成拉回确认的信号。桌面端 K 线图使用 TradingView Lightweight Charts 绘制蜡烛图、成交量和 MA200，不绘制 MA20、MA50。W 顶、W 底已经移除。

## 重要说明

系统默认使用 NASDAQ screener 接口获取 NASDAQ、NYSE、AMEX 普通股股票池和市值信息；日线使用 NASDAQ historical 接口，4 小时 K 线使用 Yahoo chart 数据聚合。每轮扫描都会显示最新 K 线时间，便于确认数据新鲜度。

免费接口通常不是交易所级逐笔实时行情，日线或 4 小时数据在盘中、非交易日或美股休市时可能滞后。本系统适合形态预筛和盘后复盘，不应直接作为下单依据。如果后续需要分钟级或逐笔推送，需要接入 Polygon、FMP、Alpha Vantage、Nasdaq Data Link 等付费行情源，并替换数据 provider。

## 快速使用

### Windows 安装版

双击安装包：

```text
release\NasdaqKlineScannerSetup.exe
```

安装后从桌面或开始菜单打开：

```text
Nasdaq Kline Scanner
```

Windows 版会以桌面软件窗口打开，本地启动 Streamlit 服务，但不会跳转外部浏览器。界面里可以设置扫描数量、形态、刷新间隔，并开启实时监测。

### Windows 免安装版

解压：

```text
release\NasdaqKlineScanner-portable.zip
```

然后双击：

```text
NasdaqKlineScanner.exe
```

## 开发环境

### Python 桌面版

建议使用 Python 3.13 或当前机器已有 Python 环境：

```powershell
cd C:\Users\DELL\Desktop\anlysisKline
pip install -r requirements.txt
```

开发启动：

```powershell
streamlit run app.py
```

桌面 WebView 启动器测试：

```powershell
python launcher.py
```

命令行单次扫描：

```powershell
python -m scanner.scan --max-symbols 100 --output output\signals.csv
```

命令行实时监测：

```powershell
python -m scanner.scan --watch --interval 300 --max-symbols 350 --output output\signals_live.csv
```

## 打包流程

### Windows exe 和安装包

一键打包：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

输出：

```text
release\NasdaqKlineScannerSetup.exe
release\NasdaqKlineScanner-portable.zip
```

只生成免安装版：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1 -SkipInstaller
```

Windows 打包依赖 PyInstaller、pywebview 和 Inno Setup。如果没有 Inno Setup，脚本仍会生成 portable zip，并提示安装 Inno Setup 后重新生成安装包。

## 测试与验收

每次修改后建议执行：

```powershell
python -m compileall launcher.py app.py scanner scripts
python scripts\smoke_test.py
python -m scanner.scan --max-symbols 10 --output output\signals_smoke.csv
```

人工验收点：

- Windows 安装版能以软件窗口打开，不跳外部浏览器。
- 股票池默认覆盖 NASDAQ、NYSE、AMEX 普通股；市值门槛和过滤关键词可在配置中调整。
- 默认形态为 2B 底部假突破，信号确认窗口为最近 1 到 3 个交易日。
- 桌面端 K 线图使用 TradingView Lightweight Charts，均线只显示 MA200。
- 页面显示最新 K 线日期。
- 开启实时监测后能按间隔自动重新扫描。

## 项目结构

```text
app.py                         Windows Streamlit 主界面
launcher.py                    Windows 桌面启动器
config.yaml                    默认配置
requirements.txt               Python 依赖
scanner\
  charts.py                    TradingView K线图和形态标注
  config.py                    配置读取
  data_sources.py              NASDAQ 股票池和日线数据源
  patterns.py                  形态识别规则
  scan.py                      命令行扫描和监测
scripts\
  smoke_test.py                Python 规则 smoke test
  build_release.ps1            Windows 打包脚本
packaging\
  NasdaqKlineScanner.spec      PyInstaller 配置
  installer.iss                Inno Setup 安装包脚本
```

## 维护建议

如果只调整筛选阈值、刷新间隔或形态参数，优先修改 `config.yaml`。

如果 NASDAQ 接口字段变化，优先检查：

```text
scanner\data_sources.py
```

## 常见问题

### 数据日期为什么不是今天？

系统扫描的是日线。盘中、盘前、盘后、周末或美股假期时，最新完整日线可能是前一个交易日。请以界面显示的最新 K 线日期为准。

### Windows 提示未知发布者怎么办？

当前 Windows 安装包没有代码签名证书，SmartScreen 可能提示未知发布者。个人使用可以选择继续运行；正式分发建议购买代码签名证书。

### 想恢复默认配置怎么办？

关闭 Windows 软件后删除：

```text
%LOCALAPPDATA%\NasdaqKlineScanner\config.yaml
```

再次启动时会从安装包内置配置重新复制。
