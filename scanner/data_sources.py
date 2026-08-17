from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from io import StringIO
from typing import Any, Iterable
import math
import re
import time

import pandas as pd
import requests
import yfinance as yf


NASDAQ_SCREENER_URL = "https://api.nasdaq.com/api/screener/stocks"
NASDAQ_HISTORY_URL = "https://api.nasdaq.com/api/quote/{symbol}/historical"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
SP500_COMPANIES_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
DOW_COMPANIES_URL = "https://en.wikipedia.org/wiki/Dow_Jones_Industrial_Average"


NASDAQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/market-activity/stocks/screener",
}


def _nasdaq_get(url: str, *, params: dict[str, Any], headers: dict[str, str], timeout: int) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            session = requests.Session()
            session.trust_env = False
            response = session.get(url, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))
    if last_error is not None:
        raise last_error
    raise RuntimeError("NASDAQ request failed without an exception.")


@dataclass(frozen=True)
class StockInfo:
    symbol: str
    yahoo_symbol: str
    name: str
    market_cap: float
    country: str = ""
    sector: str = ""
    industry: str = ""
    exchange: str = "NASDAQ"

    @property
    def market_cap_billion(self) -> float:
        return self.market_cap / 1_000_000_000


def chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def parse_market_cap(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not math.isnan(float(value)):
        return float(value)

    text = str(value).strip()
    if not text or text.upper() in {"N/A", "NA", "NONE", "NULL", "--"}:
        return None

    multiplier = 1.0
    suffix = text[-1:].upper()
    if suffix in {"K", "M", "B", "T"}:
        multiplier = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000, "T": 1_000_000_000_000}[suffix]
        text = text[:-1]

    number = re.sub(r"[^0-9.\-]", "", text)
    if not number or number in {"-", ".", "-."}:
        return None

    try:
        return float(number) * multiplier
    except ValueError:
        return None


def parse_number(value: Any) -> float | None:
    return parse_market_cap(value)


def yahoo_symbol(symbol: str) -> str:
    return symbol.strip().replace(".", "-")


def _pick(row: dict[str, Any], *names: str, default: str = "") -> Any:
    lower_row = {str(key).lower(): value for key, value in row.items()}
    for name in names:
        if name in row:
            return row[name]
        lowered = name.lower()
        if lowered in lower_row:
            return lower_row[lowered]
    return default


def _looks_like_common_equity(symbol: str, name: str) -> bool:
    if not symbol or any(token in symbol for token in ["^", "/", "$"]):
        return False

    lowered = name.lower()
    excluded_terms = [
        "warrant",
        "right",
        "unit",
        "preferred",
        "preference",
        "note due",
        "notes due",
        "bond",
        "etf",
        "etn",
        "fund",
    ]
    return not any(term in lowered for term in excluded_terms)


def is_china_related(stock: StockInfo, exclude_countries: list[str], keywords: list[str]) -> bool:
    country = stock.country.casefold()
    if any(item.casefold() in country for item in exclude_countries):
        return True

    # The screener's country field is not populated consistently for ADRs and
    # foreign issuers.  Also check the company name and ticker so configured
    # Chinese-concept markers still remove those rows when country is blank.
    name = stock.name.casefold()
    symbol = stock.symbol.casefold()
    for keyword in keywords:
        marker = str(keyword).strip().casefold()
        if not marker:
            continue
        # Short markers are treated as ticker symbols only.  This prevents a
        # marker such as ``LI`` or ``IQ`` from matching unrelated US company
        # names merely because it appears as a pair of letters.
        if marker == symbol:
            return True
        if len(marker) >= 4 and marker in name:
            return True
    return False


def normalize_universe_sources(sources: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if sources is None:
        return ["us_common"]
    if isinstance(sources, str):
        raw_sources = [sources]
    else:
        raw_sources = list(sources)

    normalized: list[str] = []
    aliases = {
        "all": "us_common",
        "allus": "us_common",
        "all_us": "us_common",
        "us": "us_common",
        "uscommon": "us_common",
        "us_common": "us_common",
        "common": "us_common",
        "commonstock": "us_common",
        "commonstocks": "us_common",
        "nasdaq": "nasdaq",
        "dow": "dow",
        "dowjones": "dow",
        "dow_jones": "dow",
        "djia": "dow",
        "sp": "sp500",
        "s&p": "sp500",
        "s&p500": "sp500",
        "s&p_500": "sp500",
        "sp500": "sp500",
        "standardpoors500": "sp500",
    }
    for source in raw_sources:
        key = re.sub(r"[\s\-.&]+", "", str(source).strip().casefold())
        canonical = aliases.get(key, key)
        if canonical and canonical not in normalized:
            normalized.append(canonical)
    return normalized or ["us_common"]


def fetch_nasdaq_screener(exchange: str = "NASDAQ", limit: int = 10_000, timeout: int = 30) -> list[dict[str, Any]]:
    params = {
        "tableonly": "true",
        "limit": str(limit),
        "offset": "0",
        "exchange": exchange.upper(),
        "download": "true",
    }
    response = _nasdaq_get(NASDAQ_SCREENER_URL, params=params, headers=NASDAQ_HEADERS, timeout=timeout)
    payload = response.json()
    rows = payload.get("data", {}).get("rows", [])
    if not isinstance(rows, list):
        raise ValueError("NASDAQ screener response did not contain a row list.")
    return rows


def fetch_screener_rows(
    exchanges: list[str] | tuple[str, ...] | None = None,
    timeout: int = 30,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for exchange in exchanges or ["NASDAQ"]:
        exchange_name = str(exchange).strip().upper()
        if not exchange_name:
            continue
        try:
            exchange_rows = fetch_nasdaq_screener(exchange=exchange_name, timeout=timeout)
        except Exception:
            continue
        for row in exchange_rows:
            symbol = str(_pick(row, "symbol")).strip().upper()
            key = (exchange_name, symbol)
            if symbol and key not in seen:
                next_row = dict(row)
                next_row.setdefault("exchange", exchange_name)
                rows.append(next_row)
                seen.add(key)
    return rows


def fetch_wikipedia_table(url: str, timeout: int = 30) -> list[pd.DataFrame]:
    response = requests.get(url, headers=NASDAQ_HEADERS, timeout=timeout)
    response.raise_for_status()
    return pd.read_html(StringIO(response.text))


def fetch_sp500_constituents(timeout: int = 30) -> list[dict[str, Any]]:
    tables = fetch_wikipedia_table(SP500_COMPANIES_URL, timeout=timeout)
    table = next((item for item in tables if {"Symbol", "Security"}.issubset(set(map(str, item.columns)))), None)
    if table is None:
        return []
    rows: list[dict[str, Any]] = []
    for _, row in table.iterrows():
        rows.append(
            {
                "symbol": str(row.get("Symbol", "")).strip(),
                "name": str(row.get("Security", "")).strip(),
                "sector": str(row.get("GICS Sector", "")).strip(),
                "industry": str(row.get("GICS Sub-Industry", "")).strip(),
                "index_source": "S&P500",
            }
        )
    return rows


def fetch_dow_constituents(timeout: int = 30) -> list[dict[str, Any]]:
    tables = fetch_wikipedia_table(DOW_COMPANIES_URL, timeout=timeout)
    table = next((item for item in tables if {"Company", "Symbol"}.issubset(set(map(str, item.columns)))), None)
    if table is None:
        return []
    rows: list[dict[str, Any]] = []
    for _, row in table.iterrows():
        rows.append(
            {
                "symbol": str(row.get("Symbol", "")).strip(),
                "name": str(row.get("Company", "")).strip(),
                "sector": str(row.get("Sector", "")).strip(),
                "exchange": str(row.get("Exchange", "")).strip(),
                "index_source": "DOW",
            }
        )
    return rows


def row_to_stock(row: dict[str, Any], fallback: dict[str, Any] | None = None) -> StockInfo | None:
    fallback = fallback or {}
    symbol = str(_pick(row, "symbol", default=_pick(fallback, "symbol"))).strip()
    name = str(_pick(row, "name", "securityName", default=_pick(fallback, "name", "securityName"))).strip()
    if not symbol or not _looks_like_common_equity(symbol, name):
        return None

    market_cap = parse_market_cap(_pick(row, "marketCap", "marketcap", default=_pick(fallback, "marketCap", "marketcap")))
    return StockInfo(
        symbol=symbol,
        yahoo_symbol=yahoo_symbol(symbol),
        name=name,
        market_cap=market_cap or 0.0,
        country=str(_pick(row, "country", default=_pick(fallback, "country"))).strip(),
        sector=str(_pick(row, "sector", default=_pick(fallback, "sector"))).strip(),
        industry=str(_pick(row, "industry", default=_pick(fallback, "industry"))).strip(),
        exchange=str(_pick(row, "exchange", default=_pick(fallback, "exchange", default=""))).strip() or "NASDAQ",
    )


def build_universe(
    min_market_cap: float,
    max_symbols: int | None = None,
    exclude_countries: list[str] | None = None,
    china_name_keywords: list[str] | None = None,
    timeout: int = 30,
    sources: list[str] | tuple[str, ...] | str | None = None,
    screener_exchanges: list[str] | tuple[str, ...] | None = None,
) -> list[StockInfo]:
    if exclude_countries is None:
        exclude_countries = ["China", "Hong Kong", "Macau"]
    if china_name_keywords is None:
        china_name_keywords = ["China", "Chinese", "Beijing", "Shanghai", "Shenzhen"]
    sources = normalize_universe_sources(sources)

    screener_rows = fetch_screener_rows(screener_exchanges or ["NASDAQ", "NYSE", "AMEX"], timeout=timeout)
    screener_by_symbol = {str(_pick(row, "symbol")).strip().upper(): row for row in screener_rows}
    selected_rows: dict[str, dict[str, Any]] = {}

    if "us_common" in sources:
        for row in screener_rows:
            symbol = str(_pick(row, "symbol")).strip().upper()
            if symbol:
                selected_rows[symbol] = row

    if "nasdaq" in sources:
        for row in screener_rows:
            exchange = str(_pick(row, "exchange")).strip().upper()
            if exchange == "NASDAQ":
                symbol = str(_pick(row, "symbol")).strip().upper()
                if symbol:
                    selected_rows[symbol] = row

    if "sp500" in sources:
        for row in fetch_sp500_constituents(timeout=timeout):
            symbol = str(_pick(row, "symbol")).strip().upper()
            if symbol:
                selected_rows[symbol] = {**row, **screener_by_symbol.get(symbol, {})}

    if "dow" in sources:
        for row in fetch_dow_constituents(timeout=timeout):
            symbol = str(_pick(row, "symbol")).strip().upper()
            if symbol:
                selected_rows[symbol] = {**row, **screener_by_symbol.get(symbol, {})}

    universe: list[StockInfo] = []
    for symbol, row in selected_rows.items():
        fallback = screener_by_symbol.get(symbol, {})
        stock = row_to_stock(row, fallback=fallback)
        if stock is None:
            continue
        if stock.market_cap < min_market_cap:
            continue
        if is_china_related(stock, exclude_countries, china_name_keywords):
            continue
        universe.append(stock)

    universe.sort(key=lambda item: (item.market_cap, item.symbol), reverse=True)
    if max_symbols and max_symbols > 0:
        universe = universe[:max_symbols]
    return universe


def _period_start(period: str) -> pd.Timestamp:
    today = pd.Timestamp.today().normalize()
    match = re.fullmatch(r"(\d+)([a-zA-Z]+)", str(period).strip())
    if not match:
        return today - pd.DateOffset(years=2)

    amount = int(match.group(1))
    unit = match.group(2).lower()
    if unit in {"y", "yr", "year", "years"}:
        return today - pd.DateOffset(years=amount)
    if unit in {"mo", "mon", "month", "months"}:
        return today - pd.DateOffset(months=amount)
    if unit in {"d", "day", "days"}:
        return today - pd.DateOffset(days=amount)
    return today - pd.DateOffset(years=2)


def fetch_nasdaq_ohlcv(symbol: str, period: str = "2y", timeout: int = 30) -> pd.DataFrame:
    start = _period_start(period)
    end = pd.Timestamp.today().normalize()
    clean_symbol = symbol.replace("-", ".").upper()
    params = {
        "assetclass": "stocks",
        "fromdate": start.date().isoformat(),
        "todate": end.date().isoformat(),
        "limit": "9999",
    }
    headers = {
        **NASDAQ_HEADERS,
        "Referer": f"https://www.nasdaq.com/market-activity/stocks/{clean_symbol.lower()}/historical",
    }
    response = _nasdaq_get(NASDAQ_HISTORY_URL.format(symbol=clean_symbol), params=params, headers=headers, timeout=timeout)
    rows = response.json().get("data", {}).get("tradesTable", {}).get("rows", [])
    if not rows:
        return pd.DataFrame()

    records: list[dict[str, Any]] = []
    for row in rows:
        date = pd.to_datetime(row.get("date"), errors="coerce")
        open_price = parse_number(row.get("open"))
        high = parse_number(row.get("high"))
        low = parse_number(row.get("low"))
        close = parse_number(row.get("close"))
        volume = parse_number(row.get("volume"))
        if pd.isna(date) or None in {open_price, high, low, close, volume}:
            continue
        records.append(
            {
                "Date": date,
                "Open": float(open_price),
                "High": float(high),
                "Low": float(low),
                "Close": float(close),
                "Volume": float(volume),
            }
        )

    if not records:
        return pd.DataFrame()
    frame = pd.DataFrame(records).set_index("Date").sort_index()
    return _normalize_price_frame(frame)


def _normalize_price_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame

    normalized = frame.copy()
    normalized.columns = [str(column).title() for column in normalized.columns]
    expected = ["Open", "High", "Low", "Close", "Volume"]
    missing = [column for column in expected if column not in normalized.columns]
    if missing:
        return pd.DataFrame()

    normalized = normalized.dropna(subset=["Open", "High", "Low", "Close"])
    normalized = normalized[~normalized.index.duplicated(keep="last")]
    normalized = normalized.sort_index()
    if getattr(normalized.index, "tz", None) is not None:
        normalized.index = normalized.index.tz_localize(None)
    return normalized


def _is_daily_interval(interval: str) -> bool:
    return str(interval).strip().casefold() in {"1d", "d", "day", "daily"}


def _is_four_hour_interval(interval: str) -> bool:
    return str(interval).strip().casefold() in {"4h", "4hr", "4hour", "4hours"}


def _yahoo_download_interval(interval: str) -> str:
    if _is_four_hour_interval(interval):
        return "1h"
    return str(interval).strip() or "1d"


def _yahoo_download_period(period: str, interval: str) -> str:
    if not _is_four_hour_interval(interval):
        return str(period).strip() or "2y"

    text = str(period).strip().casefold()
    match = re.fullmatch(r"(\d+)([a-z]+)", text)
    if not match:
        return "700d"

    amount = int(match.group(1))
    unit = match.group(2)
    if unit in {"d", "day", "days"}:
        return f"{min(amount, 700)}d"
    if unit in {"mo", "mon", "month", "months"}:
        return f"{min(amount * 31, 700)}d"
    if unit in {"y", "yr", "year", "years"}:
        return f"{min(amount * 365, 700)}d"
    return "700d"


def _period_seconds(period: str, interval: str) -> int:
    text = _yahoo_download_period(period, interval).casefold()
    match = re.fullmatch(r"(\d+)([a-z]+)", text)
    if not match:
        return 700 * 86_400 if _is_four_hour_interval(interval) else 2 * 365 * 86_400

    amount = int(match.group(1))
    unit = match.group(2)
    if unit.startswith("d"):
        return amount * 86_400
    if unit.startswith("mo"):
        return amount * 31 * 86_400
    if unit.startswith("y"):
        return amount * 365 * 86_400
    return 700 * 86_400


def _resample_ohlcv(frame: pd.DataFrame, interval: str) -> pd.DataFrame:
    clean = _normalize_price_frame(frame)
    if clean.empty or not _is_four_hour_interval(interval):
        return clean

    resampled = clean.resample("4h", origin="start_day", offset="9h30min").agg(
        {
            "Open": "first",
            "High": "max",
            "Low": "min",
            "Close": "last",
            "Volume": "sum",
        }
    )
    return _normalize_price_frame(resampled)


def fetch_yahoo_chart_ohlcv(symbol: str, period: str, interval: str, timeout: int = 30) -> pd.DataFrame:
    end = int(time.time())
    start = end - _period_seconds(period, interval)
    params = {
        "period1": str(start),
        "period2": str(end),
        "interval": _yahoo_download_interval(interval),
        "events": "history",
        "includePrePost": "false",
    }
    response = requests.get(
        YAHOO_CHART_URL.format(symbol=symbol),
        params=params,
        headers=NASDAQ_HEADERS,
        timeout=timeout,
    )
    response.raise_for_status()
    result = (response.json().get("chart", {}).get("result") or [None])[0]
    if not result:
        return pd.DataFrame()

    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    if not timestamps or not quote:
        return pd.DataFrame()

    frame = pd.DataFrame(
        {
            "Open": quote.get("open"),
            "High": quote.get("high"),
            "Low": quote.get("low"),
            "Close": quote.get("close"),
            "Volume": quote.get("volume"),
        },
        index=pd.to_datetime(timestamps, unit="s"),
    )
    return _resample_ohlcv(frame, interval)


def _extract_symbol_frame(raw: pd.DataFrame, symbol: str, batch_size: int) -> pd.DataFrame:
    if raw.empty:
        return pd.DataFrame()

    if isinstance(raw.columns, pd.MultiIndex):
        level_zero = set(map(str, raw.columns.get_level_values(0)))
        level_one = set(map(str, raw.columns.get_level_values(1)))
        if symbol in level_zero:
            return _normalize_price_frame(raw[symbol])
        if symbol in level_one:
            return _normalize_price_frame(raw.xs(symbol, axis=1, level=1))
        return pd.DataFrame()

    if batch_size == 1:
        return _normalize_price_frame(raw)
    return pd.DataFrame()


def fetch_ohlcv_batch(
    symbols: list[str],
    period: str = "2y",
    interval: str = "1d",
    batch_size: int = 60,
    pause_seconds: float = 0.75,
    retries: int = 2,
    provider: str = "nasdaq",
    timeout: int = 30,
    workers: int = 4,
) -> dict[str, pd.DataFrame]:
    histories: dict[str, pd.DataFrame] = {}
    clean_symbols = [symbol for symbol in symbols if symbol]
    effective_provider = provider.casefold()
    use_nasdaq_daily = effective_provider == "nasdaq" and _is_daily_interval(interval)

    if use_nasdaq_daily:
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(fetch_nasdaq_ohlcv, symbol, period, timeout): symbol
                    for symbol in clean_symbols
                }
                for future in as_completed(futures):
                    symbol = futures[future]
                    try:
                        frame = future.result()
                        if not frame.empty:
                            histories[symbol] = frame
                    except Exception:
                        pass
            return histories

        for index, symbol in enumerate(clean_symbols, start=1):
            try:
                frame = fetch_nasdaq_ohlcv(symbol, period=period, timeout=timeout)
                if not frame.empty:
                    histories[symbol] = frame
            except Exception:
                pass
            if pause_seconds and index < len(clean_symbols):
                time.sleep(pause_seconds)
        return histories

    if _is_four_hour_interval(interval):
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(fetch_yahoo_chart_ohlcv, symbol, period, interval, timeout): symbol
                    for symbol in clean_symbols
                }
                for future in as_completed(futures):
                    symbol = futures[future]
                    try:
                        frame = future.result()
                        if not frame.empty:
                            histories[symbol] = frame
                    except Exception:
                        pass
            return histories

        for index, symbol in enumerate(clean_symbols, start=1):
            try:
                frame = fetch_yahoo_chart_ohlcv(symbol, period=period, interval=interval, timeout=timeout)
                if not frame.empty:
                    histories[symbol] = frame
            except Exception:
                pass
            if pause_seconds and index < len(clean_symbols):
                time.sleep(pause_seconds)
        return histories

    for batch in chunks(clean_symbols, max(1, batch_size)):
        raw = _download_with_retries(
            batch,
            _yahoo_download_period(period, interval),
            _yahoo_download_interval(interval),
            retries,
            pause_seconds,
        )

        for symbol in batch:
            frame = _extract_symbol_frame(raw, symbol, len(batch))
            if not frame.empty:
                histories[symbol] = _resample_ohlcv(frame, interval)
            else:
                try:
                    yahoo_frame = fetch_yahoo_chart_ohlcv(symbol, period=period, interval=interval, timeout=timeout)
                    if not yahoo_frame.empty:
                        histories[symbol] = yahoo_frame
                        continue
                except Exception:
                    pass
                if not _is_daily_interval(interval):
                    continue
                try:
                    fallback = fetch_nasdaq_ohlcv(symbol, period=period, timeout=timeout)
                    if not fallback.empty:
                        histories[symbol] = fallback
                except Exception:
                    pass

        if pause_seconds:
            time.sleep(pause_seconds)

    return histories


def _download_with_retries(
    batch: list[str],
    period: str,
    interval: str,
    retries: int,
    pause_seconds: float,
) -> pd.DataFrame:
    last_frame = pd.DataFrame()
    for attempt in range(max(1, retries + 1)):
        try:
            frame = yf.download(
                tickers=batch,
                period=period,
                interval=interval,
                group_by="ticker",
                auto_adjust=False,
                threads=False,
                progress=False,
            )
            if not frame.empty:
                return frame
            last_frame = frame
        except Exception:
            last_frame = pd.DataFrame()

        if attempt < retries:
            time.sleep(pause_seconds * (attempt + 1))
    return last_frame


def fetch_single_ohlcv(symbol: str, period: str = "2y", interval: str = "1d") -> pd.DataFrame:
    return fetch_ohlcv_batch([symbol], period=period, interval=interval, batch_size=1).get(symbol, pd.DataFrame())
