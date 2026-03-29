from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
from tqdm import tqdm

try:
    from .gpt_call import gpt_inference
except ImportError:
    from gpt_call import gpt_inference


MODEL_NAME = "gpt-5.2"
SIGNAL_TICKER_INPUT_TYPE = "ticker_news"
FILTER_INPUT_TYPE = "filter_news"


def process_row(index: int, content: str):
    signal_output, signal_extracted, signal_latency = gpt_inference(SIGNAL_TICKER_INPUT_TYPE, "", content, "", MODEL_NAME)
    filter_output, filter_extracted, filter_latency = gpt_inference(FILTER_INPUT_TYPE, "", content, "", MODEL_NAME)
    return index, signal_output, signal_extracted, signal_latency, filter_output, filter_extracted, filter_latency


def parse_args():
    parser = argparse.ArgumentParser(description="Run parallel model testing on a CSV with a `content` column.")
    parser.add_argument("input_csv", type=Path)
    parser.add_argument("output_csv", type=Path)
    parser.add_argument("--max-workers", type=int, default=10)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    df = pd.read_csv(args.input_csv)
    df["ai_output"] = None
    df["ai_filter_output"] = None
    df["signal_ai"] = None
    df["ticker_ai"] = None
    df["filter_ai"] = None
    df["latency_signal"] = None
    df["latency_filter"] = None

    with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
        futures = {
            executor.submit(process_row, index, row["content"]): index
            for index, row in df.iterrows()
        }
        for future in tqdm(as_completed(futures), total=len(df)):
            index, signal_output, signal_extracted, signal_latency, filter_output, filter_extracted, filter_latency = future.result()
            df.at[index, "ai_output"] = signal_output
            df.at[index, "ai_filter_output"] = filter_output
            df.at[index, "ticker_ai"] = signal_extracted[0] if len(signal_extracted) > 0 else None
            df.at[index, "signal_ai"] = signal_extracted[1] if len(signal_extracted) > 1 else None
            df.at[index, "filter_ai"] = filter_extracted[0] if filter_extracted else None
            df.at[index, "latency_signal"] = signal_latency
            df.at[index, "latency_filter"] = filter_latency

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.output_csv, index=False)


if __name__ == "__main__":
    main()
