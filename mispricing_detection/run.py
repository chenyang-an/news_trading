from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def parse_args():
    parser = argparse.ArgumentParser(description="Run mispricing screening from prepared ticker files.")
    parser.add_argument("--ipo-file", type=Path, required=True)
    parser.add_argument("--gainers-file", type=Path, required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    current_dir = Path(__file__).resolve().parent
    runtime_dir = current_dir.parent / "runtime" / "mispricing_detection" / datetime.now().strftime("%Y-%m-%d")
    runtime_dir.mkdir(parents=True, exist_ok=True)

    script_screen = current_dir / "ibkr_option_stock_parallel_updated.py"
    script_graph = current_dir / "graph_result.py"
    filtered_csv = runtime_dir / "screening_result_filtered.csv"
    plot_file = runtime_dir / "mispricing_result.png"

    subprocess.run(
        [
            sys.executable,
            str(script_screen),
            "--ipo-file",
            str(args.ipo_file),
            "--gainers-file",
            str(args.gainers_file),
        ],
        check=True,
    )
    subprocess.run(
        [sys.executable, str(script_graph), str(filtered_csv), "--output", str(plot_file)],
        check=True,
    )


if __name__ == "__main__":
    main()
