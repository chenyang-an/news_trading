from __future__ import annotations

import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


START_TIME_STR = "09:30"
MONTH = None
DAY = None
_LAST_STATUS_LEN = 0


def print_status_line(message: str) -> None:
    global _LAST_STATUS_LEN
    terminal_width = shutil.get_terminal_size((120, 20)).columns
    visible = message[: max(1, terminal_width - 1)]
    sys.stdout.write("\r" + visible.ljust(_LAST_STATUS_LEN))
    sys.stdout.flush()
    _LAST_STATUS_LEN = len(visible)


def get_market_status() -> bool:
    now = datetime.now(ZoneInfo("America/New_York"))
    if MONTH is not None and now.month != MONTH:
        return False
    if DAY is not None and now.day != DAY:
        return False
    current_time = now.time()
    open_time = datetime.strptime(START_TIME_STR, "%H:%M").time()
    close_time = datetime.strptime("15:55", "%H:%M").time()
    return open_time <= current_time <= close_time


def main() -> None:
    script_name = Path(__file__).with_name("trade_async.py")
    process = None
    start_counter = 0

    while True:
        now_et = datetime.now(ZoneInfo("America/New_York"))
        is_open = get_market_status()
        print_status_line(f"[{now_et}] {'wrapper active' if is_open else 'waiting for market window'}")

        if is_open and process is None:
            start_counter += 1
            if start_counter > 10:
                print("\nretried 10 times, stop.")
                return
            process = subprocess.Popen([sys.executable, "-u", str(script_name)])

        if process is not None and process.poll() is not None:
            print(f"\n[{datetime.now()}] bot finished.")
            process = None

        if not is_open and process is not None:
            process.wait()
            process = None

        time.sleep(5)


if __name__ == "__main__":
    main()
