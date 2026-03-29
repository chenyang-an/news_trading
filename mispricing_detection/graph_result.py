from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd


def parse_args():
    parser = argparse.ArgumentParser(description="Plot edge vs execution cost from screening results.")
    parser.add_argument("input_csv", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    df = pd.read_csv(args.input_csv)
    df["expiry"] = pd.to_datetime(df["expiry"], format="%Y-%m-%d")
    df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.tz_localize(None)
    df["fwd"] = df["call_mid"] - df["put_mid"] + df["strike"]
    df["spread_fwd_pct"] = ((df["call_ask"] - df["put_bid"]) - (df["call_bid"] - df["put_ask"])) / df["stock_mid"] * 100
    df["spread_stock_pct"] = (df["stock_ask"] - df["stock_bid"]) / df["stock_mid"] * 100
    df["execution_cost_pct"] = df["spread_fwd_pct"] * 0.5 + df["spread_stock_pct"] * 0.5
    df["edge_pct"] = (1 - df["fwd"] / df["stock_mid"]).abs() * 100
    df["tag"] = df["ticker"] + "_" + df["expiry"].dt.strftime("%m") + "_" + df["strike"].astype(str)
    df = df[df["edge_pct"] >= df["execution_cost_pct"]]
    df.set_index("tag")[["edge_pct", "execution_cost_pct"]].plot.bar(figsize=(16, 6))
    plt.subplots_adjust(bottom=0.35)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(args.output, dpi=150, bbox_inches="tight")
    else:
        plt.show()


if __name__ == "__main__":
    main()
