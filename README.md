# NASDAQ 日线形态扫描系统

这是一个面向 Windows 桌面使用的 NASDAQ 日线形态扫描工具。系统会获取 NASDAQ 股票池，过滤中概股和市值低于 1000 亿美元的股票，再用日线 K 线筛选：

- 头肩底
- 头肩顶
- 2B 底部假跌破：小盘整后快速跌破，下一根 K 线拉回区间
- 2B 顶部假突破：小盘整后快速突破，下一根 K 线跌回区间

界面使用 Streamlit + Plotly，安装版通过桌面 WebView 窗口打开，不跳转到外部浏览器。K 线图只绘制 MA200，并标注形态关键点、颈线和 2B 盘整区间。

## 使用流程

### 安装版使用

1. 双击安装包：

```text
release\NasdaqKlineScannerSetup.exe
```

2. 安装完成后，从桌面或开始菜单打开：

```text
Nasdaq Kline Scanner
```

3. 软件会自动启动本地服务，并在自己的桌面窗口里打开界面。

4. 在侧边栏设置扫描参数：

- 最低市值：默认 1000 亿美元
- 最多扫描股票数：默认 350
- K 线周期：默认 2 年日线
- 形态：头肩底、头肩顶、2B 底部假跌破、2B 顶部假突破
- 实时监控：开启后按刷新间隔自动重新扫描

5. 点击“开始扫描”，查看信号表和 K 线图。

### 免安装版使用

解压：

```text
release\NasdaqKlineScanner-portable.zip
```

然后双击：

```text
NasdaqKlineScanner.exe
```

### 数据和配置位置

安装版和便携版都会把用户配置、运行状态和输出文件放在：

```text
%LOCALAPPDATA%\NasdaqKlineScanner
```

常见文件：

- `config.yaml`: 用户侧配置文件，首次启动时从内置配置复制
- `output\signals_live.csv`: 实时监控输出
- `server.json`: 当前本地服务端口和进程信息

如果修改了项目里的 `config.yaml` 并重新打包，已安装用户本地已有的 `%LOCALAPPDATA%\NasdaqKlineScanner\config.yaml` 不会被自动覆盖。需要恢复默认配置时，可以删除用户目录里的 `config.yaml`，再重新启动软件。

## 数据源说明

默认使用：

- NASDAQ screener 接口获取股票池、市值、国家/地区字段
- NASDAQ historical 接口获取日线 OHLCV
- Yahoo Finance/yfinance 保留为备用行情源

当前默认请求 `todate=今天` 的 NASDAQ 日线历史接口，并在结果中写出：

- `data_provider`
- `latest_bar_date`
- 数据检查时间
- 滞后天数
- 是否有股票落后于全市场最新 K 线日期

免费数据通常不是交易所级实时行情，可能存在延迟、限频、字段缺失或接口变动。这个系统适合盘后/日线预筛，不应直接作为下单依据。若要分钟级或逐笔实时推送，需要接 Polygon、FMP、Alpha Vantage、Nasdaq Data Link 等付费行情源，并替换 `scanner/data_sources.py` 中的数据 provider。

## 开发流程

### 环境准备

建议使用 Python 3.13 或当前机器已有 Python 环境。

```powershell
cd C:\Users\DELL\Desktop\anlysisKline
pip install -r requirements.txt
```

### 本地开发启动

开发时可以直接用 Streamlit：

```powershell
streamlit run app.py
```

浏览器打开 Streamlit 提供的本地地址即可。

也可以用桌面启动器源码测试：

```powershell
python launcher.py
```

这会启动本地服务并打开桌面 WebView 窗口。

### 命令行扫描

单次扫描：

```powershell
python -m scanner.scan --max-symbols 100 --output output\signals.csv
```

后台轮询监控：

```powershell
python -m scanner.scan --watch --interval 300 --max-symbols 350 --output output\signals_live.csv
```

`--interval` 是刷新秒数，按 `Ctrl+C` 停止。

### 测试和检查

每次改动后建议跑：

```powershell
python -m compileall launcher.py app.py scanner scripts
python scripts\smoke_test.py
python -m scanner.scan --max-symbols 10 --output output\signals_smoke.csv
```

检查点：

- Python 文件能编译
- smoke test 通过
- 真实 NASDAQ 小样本能拉到数据
- 输出 CSV 不包含已废弃形态
- 页面或桌面窗口能打开

## 项目结构

```text
app.py                         Streamlit 主界面
launcher.py                    桌面版启动器，负责启动服务和 WebView 窗口
config.yaml                    默认配置
requirements.txt               Python 依赖
scanner\
  charts.py                    K 线图绘制和形态标注
  config.py                    配置读取
  data_sources.py              股票池和 K 线数据源
  patterns.py                  形态识别规则
  scan.py                      命令行扫描和数据新鲜度汇总
scripts\
  smoke_test.py                规则 smoke test
  build_release.ps1            Windows 打包脚本
packaging\
  NasdaqKlineScanner.spec      PyInstaller 配置
  installer.iss                Inno Setup 安装包脚本
release\                       打包输出目录
dist\                          PyInstaller 发行目录，已在 .gitignore 忽略
build\                         PyInstaller 构建缓存，已在 .gitignore 忽略
```

## 配置和调参

主要配置在 `config.yaml`。

股票池：

- `universe.min_market_cap`: 默认 `100000000000`，即 1000 亿美元
- `universe.max_symbols`: 最多扫描股票数
- `universe.exclude_countries`: 排除国家/地区
- `universe.china_name_keywords`: 中概股名称关键词过滤

数据：

- `data.provider`: 默认 `nasdaq`
- `data.period`: 默认 `2y`
- `data.interval`: 默认 `1d`
- `data.nasdaq_workers`: NASDAQ 数据并发抓取线程数
- `data.max_stale_calendar_days`: 最新 K 线允许滞后天数

监控：

- `monitor.refresh_seconds`: 自动刷新间隔
- `monitor.output_path`: 实时监控输出 CSV
- `monitor.write_output`: 是否每轮写 CSV

形态：

- `patterns.inverse_head_shoulders.*`: 头肩底肩部相似度、头部深度、颈线相似度
- `patterns.head_shoulders_top.*`: 头肩顶肩部相似度、头部高度、颈线相似度
- `patterns.two_b.*`: 盘整天数、箱体宽度、跌破/突破幅度、拉回缓冲

图表：

- `chart.days`: 默认 `300`，为了完整显示 MA200
- `chart.height`: 图表高度

## 打包流程

### 一键打包

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

构建结果：

- `release\NasdaqKlineScannerSetup.exe`: Windows 安装包
- `release\NasdaqKlineScanner-portable.zip`: 免安装便携版

### 只生成便携版

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1 -SkipInstaller
```

### 打包依赖

打包使用：

- PyInstaller：把 Python 项目冻结成 Windows exe
- pywebview：桌面 WebView 窗口
- Inno Setup：生成安装向导

如果本机没有 Inno Setup，构建脚本仍会生成便携版 zip，并提示安装 Inno Setup 后重新生成安装包。

安装 Inno Setup：

```powershell
winget install --id JRSoftware.InnoSetup -e --accept-package-agreements --accept-source-agreements
```

### 打包后验证

打包完成后建议执行以下验证：

1. 双击 `release\NasdaqKlineScannerSetup.exe` 安装。
2. 从桌面或开始菜单打开 `Nasdaq Kline Scanner`。
3. 确认打开的是软件窗口，不是外部浏览器。
4. 点击“开始扫描”，确认能拉取真实 NASDAQ 数据。
5. 检查数据校验是否显示最新 K 线日期。
6. 卸载软件，确认能正常删除安装目录。

开发机也可以用命令验证服务模式：

```powershell
dist\NasdaqKlineScanner\NasdaqKlineScanner.exe --server --port 8562
```

然后访问：

```text
http://127.0.0.1:8562
```

## 发布维护流程

每次准备发布新安装包时，建议按这个顺序：

1. 修改规则、界面或配置。
2. 更新 README 中对应说明。
3. 跑编译和 smoke test：

```powershell
python -m compileall launcher.py app.py scanner scripts
python scripts\smoke_test.py
```

4. 跑真实小样本扫描：

```powershell
python -m scanner.scan --max-symbols 10 --output output\signals_smoke.csv
```

5. 重新打包：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

6. 安装 `release\NasdaqKlineScannerSetup.exe` 做一次人工验收。
7. 将 `release\NasdaqKlineScannerSetup.exe` 作为最终交付文件。

## 常见问题

### Windows 提示未知发布者

当前安装包没有数字签名，Windows 可能提示“未知发布者”。这是未签名安装包的正常表现，可以选择“仍要运行”。如果要正式分发给更多用户，建议购买代码签名证书并对安装包签名。

### 打开软件后端口被占用

启动器会自动从 `8501` 往后寻找空闲端口。当前端口信息保存在：

```text
%LOCALAPPDATA%\NasdaqKlineScanner\server.json
```

如果异常，可以关闭相关 `NasdaqKlineScanner.exe` 进程，删除 `server.json` 后重启。

### 数据日期看起来不是今天

系统扫描的是日线。非美股交易日、盘前、盘中或美股假日时，最新完整日线可能是前一个交易日。页面会显示 `latest_bar_date` 和滞后天数。

### 想恢复默认配置

关闭软件后删除：

```text
%LOCALAPPDATA%\NasdaqKlineScanner\config.yaml
```

再次启动时会从安装包内置配置重新复制。

## 风险提示

规则是启发式扫描，不是技术分析的唯一标准。建议把结果当作候选池，再人工复核图形、成交量、财报和行业背景。免费行情源可能延迟或限频，不应直接作为下单依据。
