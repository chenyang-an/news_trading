from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from datetime import time as dt_time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

from ib_insync import IB, Crypto, LimitOrder, MarketOrder, Stock

try:
    from .ai_judge import gpt_inference, news_filter_words
    from .utils import send_message, send_pushover, write_jsonl
except ImportError:
    from ai_judge import gpt_inference, news_filter_words
    from utils import send_message, send_pushover, write_jsonl


TEST_MODE = False
AI_FILTER_ENABLED = True
POLL_INTERVAL = 0.5
MAX_STOCK_HOLD_TIME = 300
POSITION_CLEARING_INTERVAL = 5
SINGLE_TRADE_AMOUNT = 10000.0
EXIT_UPSIDE_THRESHOLD = 0.03
EXIT_DOWNSIDE_THRESHOLD = -0.02
MODEL_NAME_SIGNAL = "gpt-5.2"
MODEL_NAME_FILTER = "gpt-5.2"
ORDER_TIF = "DAY"
ORDER_WAITING_TIME_ENTER = 2.0
ORDER_WAITING_TIME_EXIT = 10.0
SHUTDOWN_HOUR = 15
SHUTDOWN_MINUTE = 55
ENABLE_TRADABLE_SYMBOL_FILTER = False
MESSAGE_RECIPIENTS: list[str] = []

BASE_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = BASE_DIR / "runtime"
DATA_DIR = BASE_DIR / "trading" / "data"
LOG_DIR = RUNTIME_DIR / "logs" / datetime.now().strftime("%Y-%m-%d")
DB_PATH = RUNTIME_DIR / ("news_database_test.db" if TEST_MODE else "news_database.db")
TRADE_LOG_PATH = LOG_DIR / "profit.jsonl"
APP_LOG_PATH = LOG_DIR / "trade.log"
TRADABLE_SYMBOLS_PATH = DATA_DIR / "tradable_symbols.json"

LOG_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("TradingBot")
logger.setLevel(logging.INFO)
if not logger.handlers:
    file_handler = RotatingFileHandler(APP_LOG_PATH, maxBytes=5 * 1024 * 1024, backupCount=5)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)


class PriceTimeoutError(Exception):
    pass


class Trader:
    def __init__(self) -> None:
        self.ib = IB()
        self.positions_meta: dict[str, dict[str, datetime]] = {}
        self.processing_symbols: set[str] = set()
        self.tradable_symbols = self._load_tradable_symbols()

    def _load_tradable_symbols(self) -> list[str]:
        if not ENABLE_TRADABLE_SYMBOL_FILTER or not TRADABLE_SYMBOLS_PATH.exists():
            return []
        return json.loads(TRADABLE_SYMBOLS_PATH.read_text(encoding="utf-8"))

    async def connect(self) -> None:
        await self.ib.connectAsync("127.0.0.1", 2048, clientId=1)

    async def check_ibkr_connection(self) -> None:
        try:
            contract = Crypto("BTC", "PAXOS", "USD")
            ticker = self.ib.reqMktData(contract, "", False, False)
            await asyncio.sleep(2)
            logger.info("Test connection BTC last=%s", ticker.last)
            self.ib.cancelMktData(ticker.contract)
        except Exception:
            logger.error("IBKR disconnected")
            await asyncio.to_thread(send_pushover, "IBKR disconnected")
            sys.exit(1)

    async def get_current_price(self, contract) -> float:
        start = time.perf_counter()
        ticker = self.ib.reqMktData(contract, "", False, False)
        try:
            for _ in range(50):
                await asyncio.sleep(0.02)
                if ticker.ask and ticker.ask > 0:
                    return ticker.ask
            if ticker.last and ticker.last > 0:
                return ticker.last
            raise PriceTimeoutError(f"No valid price for {contract.symbol}")
        finally:
            self.ib.cancelMktData(contract)
            logger.info("get_current_price(%s) took %.3fs", contract.symbol, time.perf_counter() - start)

    async def get_contract_from_symbol(self, symbol: str):
        try:
            qualified = await self.ib.qualifyContractsAsync(Stock(symbol, "SMART", "USD"))
            return qualified[0] if qualified else None
        except Exception as exc:
            logger.error("Contract error for %s: %s", symbol, exc)
            return None

    def position_exists_for_symbol(self, symbol: str) -> bool:
        return any(
            position.contract.symbol == symbol and position.position != 0
            for position in self.ib.positions()
        )

    async def update_positions_meta(self, symbol: str, is_exiting_position: bool) -> None:
        if is_exiting_position:
            if not self.position_exists_for_symbol(symbol):
                self.positions_meta.pop(symbol, None)
            return
        if self.position_exists_for_symbol(symbol) and symbol not in self.positions_meta:
            self.positions_meta[symbol] = {"entry_time": datetime.now(ZoneInfo("America/New_York"))}

    async def execute_order(self, contract, action: str, quantity_input):
        if action not in {"BUY", "SELL"} or contract is None:
            return None, None

        try:
            current_price = await self.get_current_price(contract)
        except Exception as exc:
            logger.error("Failed to get price for %s: %s", contract.symbol, exc)
            await asyncio.to_thread(send_message, "Failed to get price", MESSAGE_RECIPIENTS)
            return None, None

        if quantity_input == "TO_BE_DECIDED":
            quantity = round(SINGLE_TRADE_AMOUNT / current_price)
            is_exiting = False
        else:
            quantity = abs(quantity_input)
            is_exiting = True

        market_open = dt_time(9, 30) <= datetime.now(ZoneInfo("America/New_York")).time() <= dt_time(16, 0)
        if market_open:
            order = MarketOrder(action, quantity, tif=ORDER_TIF)
        else:
            limit_price = round(current_price * (1.05 if action == "BUY" else 0.95), 2)
            order = LimitOrder(action, totalQuantity=quantity, lmtPrice=limit_price, tif=ORDER_TIF, outsideRth=True)

        trade = self.ib.placeOrder(contract, order)
        end_time = time.time() + (ORDER_WAITING_TIME_EXIT if is_exiting else ORDER_WAITING_TIME_ENTER)
        while not trade.isDone() and time.time() < end_time:
            await asyncio.sleep(0.1)

        if not trade.isDone():
            self.ib.cancelOrder(order)
            logger.error("Trade timeout for %s", contract.symbol)

        await self.update_positions_meta(contract.symbol, is_exiting)
        return trade, None

    def filter_row(self, news_row: dict) -> bool:
        if news_row["source"] == "wsj" and news_row["special_symbol_0"] != "Exclusive":
            return True
        return news_filter_words(news_row["content"])

    @staticmethod
    def process_signal(signal: str) -> str | None:
        if signal == "5":
            return "BUY"
        if signal == "1":
            return "SELL"
        return None

    async def position_clearing_loop(self) -> None:
        while True:
            try:
                await self.check_ibkr_connection()
                current_time = datetime.now(ZoneInfo("America/New_York"))

                for symbol in list(self.positions_meta):
                    if not self.position_exists_for_symbol(symbol):
                        self.positions_meta.pop(symbol, None)

                for position in self.ib.positions():
                    if position.position == 0:
                        continue
                    symbol = position.contract.symbol
                    if symbol not in self.positions_meta:
                        await self.update_positions_meta(symbol, False)
                        continue

                    entry_time = self.positions_meta[symbol]["entry_time"]
                    duration = current_time - entry_time
                    try:
                        current_price = await self.get_current_price(position.contract)
                    except Exception:
                        continue

                    entry_price = position.avgCost
                    price_change = (current_price - entry_price) / entry_price
                    profit_ratio = price_change if position.position > 0 else -price_change
                    price_exit = profit_ratio >= EXIT_UPSIDE_THRESHOLD or profit_ratio <= EXIT_DOWNSIDE_THRESHOLD
                    time_exit = duration >= timedelta(seconds=MAX_STOCK_HOLD_TIME)

                    if not (price_exit or time_exit):
                        continue

                    action = "SELL" if position.position > 0 else "BUY"
                    trade, _ = await self.execute_order(position.contract, action, position.position)
                    if not trade:
                        continue

                    exit_price = trade.orderStatus.avgFillPrice
                    log_message = (
                        f"Exit position: symbol={symbol}, action={action}, entry_price={entry_price}, "
                        f"exit_price={exit_price}, quantity={position.position}, time={current_time}"
                    )
                    logger.info(log_message)
                    await asyncio.to_thread(send_message, log_message, MESSAGE_RECIPIENTS)
                    write_jsonl(TRADE_LOG_PATH, log_message)

                await asyncio.sleep(POSITION_CLEARING_INTERVAL)
            except Exception:
                logger.exception("Error in position_clearing_loop")
                await asyncio.sleep(1)

    async def clear_all_positions(self) -> None:
        for _ in range(5):
            open_positions = [position for position in self.ib.positions() if position.position != 0]
            if not open_positions:
                return
            for position in open_positions:
                action = "SELL" if position.position > 0 else "BUY"
                contract = await self.get_contract_from_symbol(position.contract.symbol)
                await self.execute_order(contract, action, position.position)
            await asyncio.sleep(1)

    async def handle_news_row(self, row: sqlite3.Row) -> None:
        news_row = dict(row)
        logger.info("News received: %s", news_row["content"])
        if self.filter_row(news_row):
            return

        task_signal = asyncio.to_thread(
            gpt_inference, "ticker_news", "", news_row["content"], news_row["timestamp"], MODEL_NAME_SIGNAL
        )
        task_filter = (
            asyncio.to_thread(gpt_inference, "filter_news", "", news_row["content"], news_row["timestamp"], MODEL_NAME_FILTER)
            if AI_FILTER_ENABLED
            else asyncio.sleep(0, result=("", ["False"], 0))
        )
        (signal_output, extracted_output, latency), (_, extracted_filter, latency_filter) = await asyncio.gather(
            task_signal, task_filter
        )

        if len(extracted_output) != 2 or len(extracted_filter) != 1:
            logger.error("Invalid model output | %s", signal_output)
            return

        symbol, signal = extracted_output
        filtered = extracted_filter[0]
        logger.info(
            "Model response symbol=%s signal=%s filtered=%s latency=%.3f filter_latency=%.3f",
            symbol,
            signal,
            filtered,
            latency,
            latency_filter,
        )

        if (
            symbol in self.positions_meta
            or symbol in self.processing_symbols
            or symbol in {"", "UNKNOWN"}
            or filtered == "True"
        ):
            return
        if self.tradable_symbols and symbol not in self.tradable_symbols:
            return

        action = self.process_signal(signal)
        if not action:
            return

        self.processing_symbols.add(symbol)
        try:
            contract = await self.get_contract_from_symbol(symbol)
            trade, _ = await self.execute_order(contract, action, "TO_BE_DECIDED")
            if not trade:
                return
            for position in self.ib.positions():
                if position.contract.symbol != symbol:
                    continue
                log_message = (
                    f"Enter position: symbol={symbol}, signal={signal}, quantity={position.position}, "
                    f"avg_cost={position.avgCost}, news={news_row['content']}"
                )
                logger.info(log_message)
                await asyncio.to_thread(send_message, log_message, MESSAGE_RECIPIENTS)
                write_jsonl(TRADE_LOG_PATH, log_message)
                break
        finally:
            self.processing_symbols.discard(symbol)

    def cancel_all_subscriptions(self) -> None:
        for ticker in self.ib.tickers():
            self.ib.cancelMktData(ticker.contract)

    async def stream(self) -> None:
        logger.info("Stream start | DB=%s", DB_PATH)
        clearing_task = asyncio.create_task(self.position_clearing_loop())
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT MAX(id) as max_id FROM news")
            row = cursor.fetchone()
            last_processed_id = row["max_id"] if row and row["max_id"] else 0

            while True:
                now = datetime.now(ZoneInfo("America/New_York"))
                if now.hour == SHUTDOWN_HOUR and now.minute >= SHUTDOWN_MINUTE:
                    logger.info("Scheduled shutdown reached")
                    break

                rows = await asyncio.to_thread(
                    lambda: cursor.execute("SELECT * FROM news WHERE id > ?", (last_processed_id,)).fetchall()
                )
                for row in rows:
                    last_processed_id = max(last_processed_id, row["id"])
                    asyncio.create_task(self.handle_news_row(row))
                await asyncio.sleep(POLL_INTERVAL)
        finally:
            clearing_task.cancel()
            conn.close()


async def main() -> None:
    await asyncio.to_thread(send_pushover, "Program starts")
    trader = Trader()
    await trader.connect()
    await trader.clear_all_positions()
    try:
        await trader.stream()
    finally:
        await trader.clear_all_positions()
        trader.cancel_all_subscriptions()
        await asyncio.to_thread(send_pushover, "Program stopped")
        trader.ib.disconnect()


if __name__ == "__main__":
    logger.info("Trading bot session starting | DB=%s | LogDir=%s", DB_PATH, LOG_DIR)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("User stopped the script.")
