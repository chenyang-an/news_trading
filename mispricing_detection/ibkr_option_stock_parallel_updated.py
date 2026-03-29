from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from ib_insync import IB, Option, Stock
from massive import RESTClient
from tqdm import tqdm
from zoneinfo import ZoneInfo


BASE_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = BASE_DIR / "runtime" / "mispricing_detection"
TODAY_STR = datetime.now().strftime("%Y-%m-%d")
SCREEN_RESULT_PATH = RUNTIME_DIR / TODAY_STR / "screening_result.csv"
SCREEN_FILTERED_RESULT_PATH = RUNTIME_DIR / TODAY_STR / "screening_result_filtered.csv"
MAX_WORKERS_UPPER_BOUND = 20

COLUMNS = [
    "return_rate", "ticker", "expiry", "timestamp", "strike",
    "call_bid", "call_ask", "call_last", "call_mid",
    "put_bid", "put_ask", "put_last", "put_mid",
    "stock_bid", "stock_ask", "stock_mid", "stock_last", "stock_volume",
    "long_future_cost", "profit", "status", "error_message",
]


def _client() -> RESTClient:
    api_key = os.getenv("MASSIVE_API_KEY")
    if not api_key:
        raise RuntimeError("MASSIVE_API_KEY is not set.")
    return RESTClient(api_key)


def _is_finite_number(value) -> bool:
    try:
        return np.isfinite(float(value))
    except Exception:
        return False


def normalize_price(value):
    try:
        return value if value >= 0 else np.nan
    except Exception:
        return np.nan


def _safe_mid(bid, ask):
    bid = normalize_price(bid)
    ask = normalize_price(ask)
    if _is_finite_number(bid) and _is_finite_number(ask):
        return (bid + ask) / 2.0
    return np.nan


def convert_to_pandas_row(ticker, expiry, strike, quote_dict, status="ok", error_message=""):
    call_bid = call_ask = call_last = call_mid = np.nan
    put_bid = put_ask = put_last = put_mid = np.nan
    stock_bid = stock_ask = stock_mid = stock_last = stock_volume = np.nan

    if isinstance(quote_dict, dict):
        call = quote_dict.get("call") or {}
        put = quote_dict.get("put") or {}
        stock = quote_dict.get("stock") or {}
        call_bid, call_ask, call_last, call_mid = map(normalize_price, [call.get("bid"), call.get("ask"), call.get("last"), call.get("mid")])
        put_bid, put_ask, put_last, put_mid = map(normalize_price, [put.get("bid"), put.get("ask"), put.get("last"), put.get("mid")])
        stock_bid, stock_ask, stock_mid, stock_last, stock_volume = map(
            normalize_price,
            [stock.get("bid"), stock.get("ask"), stock.get("mid"), stock.get("last"), stock.get("volume")],
        )

    long_future_cost = call_mid - put_mid if _is_finite_number(call_mid) and _is_finite_number(put_mid) else np.nan
    profit = stock_mid - (float(strike) + long_future_cost) if _is_finite_number(stock_mid) and _is_finite_number(strike) and _is_finite_number(long_future_cost) else np.nan
    return_rate = round(profit / stock_mid, 3) if _is_finite_number(profit) and _is_finite_number(stock_mid) and stock_mid != 0 else np.nan

    if status != "error":
        required = [call_mid, put_mid, stock_mid, long_future_cost, profit, return_rate]
        if not all(_is_finite_number(x) for x in required):
            status = "missing_data"

    row = pd.DataFrame([{
        "return_rate": return_rate, "ticker": ticker, "expiry": expiry, "timestamp": datetime.now(ZoneInfo("America/New_York")),
        "strike": strike, "call_bid": call_bid, "call_ask": call_ask, "call_last": call_last, "call_mid": call_mid,
        "put_bid": put_bid, "put_ask": put_ask, "put_last": put_last, "put_mid": put_mid,
        "stock_bid": stock_bid, "stock_ask": stock_ask, "stock_mid": stock_mid, "stock_last": stock_last,
        "stock_volume": stock_volume, "long_future_cost": long_future_cost, "profit": profit,
        "status": status, "error_message": error_message,
    }])
    for column in COLUMNS:
        if column not in row.columns:
            row[column] = None
    return row[COLUMNS]


def retrieve_previous_daily_stock_price(ticker: str, max_lookback: int = 10):
    client = _client()
    today = datetime.now(ZoneInfo("US/Eastern")).date()
    for offset in range(1, max_lookback + 1):
        date_str = (today - timedelta(days=offset)).strftime("%Y-%m-%d")
        try:
            resp = client.get_daily_open_close_agg(ticker, date_str, adjusted="true")
            if resp and getattr(resp, "status", None) == "OK":
                return resp
        except Exception:
            continue
    raise RuntimeError(f"No trading day found for {ticker}")


def produce_strike_price(ticker: str, max_strikes: int):
    stock_price = retrieve_previous_daily_stock_price(ticker).close
    lower_bound = stock_price * 0.5
    upper_bound = stock_price * 1.5
    strikes = {int(lower_bound + i * (upper_bound - lower_bound) / 10) for i in range(11)}
    strikes.update({x for x in range(int(lower_bound), int(upper_bound) + 1) if x % 5 == 0})

    value = (lower_bound // 2.5) * 2.5
    if value < lower_bound:
        value += 2.5
    while value <= upper_bound:
        strikes.add(round(value, 2))
        value += 2.5

    value = (lower_bound // 0.25) * 0.25
    if value < lower_bound:
        value += 0.25
    while value <= upper_bound:
        strikes.add(round(value, 2))
        value += 0.25

    strikes = sorted(strikes, key=float)
    if len(strikes) > max_strikes:
        strikes = sorted(strikes, key=lambda x: abs(float(x) - stock_price))[:max_strikes]
        strikes = sorted(strikes, key=float)
    return strikes


def third_friday(year: int, month: int) -> datetime:
    first_day = datetime(year, month, 1)
    first_friday = first_day + timedelta(days=(4 - first_day.weekday()) % 7)
    return first_friday + timedelta(days=14)


def get_option_and_stock_quote(ib: IB, symbol: str, expiry: datetime, strike):
    expiry_str = expiry.strftime("%Y%m%d")
    call_contract = Option(symbol, expiry_str, strike, "C", "SMART")
    put_contract = Option(symbol, expiry_str, strike, "P", "SMART")
    stock_contract = Stock(symbol, "SMART", "USD")
    qualified = ib.qualifyContracts(stock_contract, call_contract, put_contract)
    if len(qualified) != 3:
        return {
            "call": {"bid": np.nan, "ask": np.nan, "last": np.nan, "mid": np.nan},
            "put": {"bid": np.nan, "ask": np.nan, "last": np.nan, "mid": np.nan},
            "stock": {"bid": np.nan, "ask": np.nan, "mid": np.nan, "last": np.nan, "volume": np.nan},
        }

    stock_contract, call_contract, put_contract = qualified
    stock_ticker = ib.reqMktData(stock_contract, "", False, False)
    call_ticker = ib.reqMktData(call_contract, "", False, False)
    put_ticker = ib.reqMktData(put_contract, "", False, False)
    ib.sleep(3)

    result = {
        "call": {"bid": call_ticker.bid, "ask": call_ticker.ask, "last": call_ticker.last, "mid": _safe_mid(call_ticker.bid, call_ticker.ask)},
        "put": {"bid": put_ticker.bid, "ask": put_ticker.ask, "last": put_ticker.last, "mid": _safe_mid(put_ticker.bid, put_ticker.ask)},
        "stock": {
            "bid": stock_ticker.bid,
            "ask": stock_ticker.ask,
            "mid": _safe_mid(stock_ticker.bid, stock_ticker.ask),
            "last": stock_ticker.last if _is_finite_number(stock_ticker.last) else stock_ticker.marketPrice(),
            "volume": stock_ticker.volume,
        },
    }
    ib.cancelMktData(call_contract)
    ib.cancelMktData(put_contract)
    ib.cancelMktData(stock_contract)
    return result


def process_one_ticker(ticker, expiry_dates, max_strikes, ib_port, client_id):
    ib = IB()
    try:
        ib.connect("127.0.0.1", ib_port, clientId=client_id)
    except Exception as exc:
        return convert_to_pandas_row(ticker, None, None, None, status="error", error_message=f"IB connect failed: {exc}")

    rows = []
    try:
        strikes = produce_strike_price(ticker, max_strikes)
        for expiry in expiry_dates:
            for strike in strikes:
                try:
                    quote_dict = get_option_and_stock_quote(ib, ticker, expiry, strike)
                    row = convert_to_pandas_row(ticker, expiry, strike, quote_dict)
                except Exception as exc:
                    row = convert_to_pandas_row(ticker, expiry, strike, None, status="error", error_message=str(exc))
                rows.append(row)
    finally:
        if ib.isConnected():
            ib.disconnect()
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=COLUMNS)


def screen_main(ticker_list: list[str]) -> None:
    SCREEN_RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df_master = pd.read_csv(SCREEN_RESULT_PATH) if SCREEN_RESULT_PATH.exists() else pd.DataFrame(columns=COLUMNS)
    expiry_dates = [third_friday(2026, month) for month in range(3, 9)]
    max_workers = min(MAX_WORKERS_UPPER_BOUND, len(ticker_list)) if ticker_list else 1

    new_dfs = []
    with ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = [
            executor.submit(process_one_ticker, ticker, expiry_dates, 40, 2048, 1000 + idx)
            for idx, ticker in enumerate(ticker_list)
        ]
        for future in tqdm(as_completed(futures), total=len(futures)):
            df_ticker = future.result()
            if df_ticker is not None and not df_ticker.empty:
                new_dfs.append(df_ticker[COLUMNS])

    if new_dfs:
        df_new = pd.concat(new_dfs, ignore_index=True)
        df_master = pd.concat([df_master, df_new], ignore_index=True)
        df_master.to_csv(SCREEN_RESULT_PATH, index=False)
        df_master[df_master["status"] == "ok"].to_csv(SCREEN_FILTERED_RESULT_PATH, index=False)


def load_tickers_from_json(ipo_file: Path, gainers_file: Path) -> list[str]:
    tickers = []
    for path in [ipo_file, gainers_file]:
        if not path.exists():
            continue
        for item in json.loads(path.read_text(encoding="utf-8")):
            if isinstance(item, list) or isinstance(item, tuple):
                tickers.append(item[0])
            elif isinstance(item, str):
                tickers.append(item)
    return tickers


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run option-stock mispricing screening from prepared ticker JSON files.")
    parser.add_argument("--ipo-file", type=Path, required=True)
    parser.add_argument("--gainers-file", type=Path, required=True)
    args = parser.parse_args()
    tickers = load_tickers_from_json(args.ipo_file, args.gainers_file)
    screen_main(tickers)
