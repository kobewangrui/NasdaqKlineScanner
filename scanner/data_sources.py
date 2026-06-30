from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Iterable
import math
import re
import time

import pandas as pd
import requests
import yfinance as yf


NASDAQ_SCREENER_URL = "https://api.nasdaq.com/api/screener/stocks"
NASDAQ_HISTORY_URL = "https://api.nasdaq.com/api/quote/{symbol}/historical"


NASDAQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/market-activity/stocks/screener",
}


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

    name = stock.name.casefold()
    return any(keyword.casefold() in name for keyword in keywords)


def fetch_nasdaq_screener(limit: int = 10_000, timeout: int = 30) -> list[dict[str, Any]]:
    params = {
        "tableonly": "true",
        "limit": str(limit),
        "offset": "0",
        "exchange": "NASDAQ",
        "download": "true",
    }
    response = requests.get(NASDAQ_SCREENER_URL, params=params, headers=NASDAQ_HEADERS, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("data", {}).get("rows", [])
    if not isinstance(rows, list):
        raise ValueError("NASDAQ screener response did not contain a row list.")
    return rows


def build_universe(
    min_market_cap: float,
    max_symbols: int | None = None,
    exclude_countries: list[str] | None = None,
    china_name_keywords: list[str] | None = None,
    timeout: int = 30,
) -> list[StockInfo]:
    exclude_countries = exclude_countries or ["China", "Hong Kong", "Macau"]
    china_name_keywords = china_name_keywords or ["China", "Chinese", "Beijing", "Shanghai", "Shenzhen"]

    rows = fetch_nasdaq_screener(timeout=timeout)
    universe: list[StockInfo] = []

    for row in rows:
        symbol = str(_pick(row, "symbol")).strip()
        name = str(_pick(row, "name", "securityName")).strip()
        market_cap = parse_market_cap(_pick(row, "marketCap", "marketcap"))

        if market_cap is None or market_cap < min_market_cap:
            continue
        if not _looks_like_common_equity(symbol, name):
            continue

        stock = StockInfo(
            symbol=symbol,
            yahoo_symbol=yahoo_symbol(symbol),
            name=name,
            market_cap=market_cap,
            country=str(_pick(row, "country")).strip(),
            sector=str(_pick(row, "sector")).strip(),
            industry=str(_pick(row, "industry")).strip(),
        )
        if is_china_related(stock, exclude_countries, china_name_keywords):
            continue
        universe.append(stock)

    universe.sort(key=lambda item: item.market_cap, reverse=True)
    if max_symbols:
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
    response = requests.get(NASDAQ_HISTORY_URL.format(symbol=clean_symbol), params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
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

    if provider.casefold() == "nasdaq":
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

    for batch in chunks(clean_symbols, max(1, batch_size)):
        raw = _download_with_retries(batch, period, interval, retries, pause_seconds)

        for symbol in batch:
            frame = _extract_symbol_frame(raw, symbol, len(batch))
            if not frame.empty:
                histories[symbol] = frame
            else:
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
