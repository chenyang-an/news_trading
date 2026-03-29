# News Trading Agent

`news_trading_agent` is a standalone, code-only subset of a larger trading workspace. It is structured as a small open-source repository containing:

- real-time news-driven trading logic
- option/stock mispricing screening logic
- model-testing utilities for headline classification workflows

This repository intentionally excludes:

- data collection and scraping code
- copied historical datasets
- copied logs
- copied key files or embedded credentials
- dependencies on external folders for runtime output

All runtime artifacts are designed to stay inside this repository.

## Repository Goals

This project is intended to provide a compact, reusable base for experimenting with:

- event-driven trading from a live SQLite news feed
- LLM-based ticker and sentiment inference
- IBKR order execution and position management
- option/stock parity-style screening workflows
- batch testing of model outputs on headline datasets

It is not a turnkey production system. Several components assume that you already operate supporting infrastructure such as:

- Interactive Brokers TWS or IB Gateway
- a process that writes incoming news rows into a SQLite `news` table
- valid API credentials supplied through environment variables
- your own operational risk controls

## Repository Layout

```text
news_trading_agent/
|- common/
|  |- db.py
|  `- __init__.py
|- trading/
|  |- ai_judge.py
|  |- run.py
|  |- trade_async.py
|  |- utils.py
|  `- __init__.py
|- mispricing_detection/
|  |- filter_result.py
|  |- graph_result.py
|  |- ibkr_option_stock_parallel_updated.py
|  |- run.py
|  |- utils.py
|  `- __init__.py
|- model_testing/
|  |- gemini_call.py
|  |- gpt_call.py
|  |- parallel_call.py
|  |- test_parallel.py
|  `- __init__.py
|- runtime/
|  `- news_database.db
`- README.md
```

## Modules

### `common`

Shared helpers used across the repository.

- [`common/db.py`](common/db.py)
  Initializes the local SQLite placeholder database and creates the `news` table schema expected by the trading loop.

### `trading`

Real-time news trading logic.

- [`trading/trade_async.py`](trading/trade_async.py)
  Main asynchronous trading loop. It:
  - polls a local SQLite `news` table
  - filters headlines
  - asks an LLM for ticker and signal inference
  - sends orders through IBKR
  - manages exits by time and simple PnL thresholds
  
  More specifically, `trade_async.py` is the operational core of the repo. Its design goal is to react to newly inserted news rows with low latency while still keeping the order-management logic simple enough to inspect. The file combines four responsibilities:
  - broker connectivity
  - event polling from the SQLite news feed
  - LLM-based headline interpretation
  - position lifecycle management

  The trading loop is intentionally event-driven rather than batch-driven. Instead of loading a file of headlines and processing them all at once, it keeps checking the `news` table for rows with `id > last_processed_id`. That means the script can sit open during market hours and respond when another process inserts new headlines.

  Internally, the main flow is:
  1. connect to IBKR
  2. clear any pre-existing positions at startup
  3. start a background task that continuously manages open positions
  4. poll the `news` table
  5. spawn an async task for each new headline
  6. classify the headline into ticker plus direction
  7. place an order if the output passes rule-based checks
  8. keep monitoring the resulting position until exit conditions are met

  The position-management side is intentionally conservative and mechanical. Once a position is opened, the script does not attempt sophisticated scaling, hedging, re-entry logic, or portfolio optimization. Instead, it tracks a small in-memory metadata record keyed by symbol and exits based on:
  - max holding time
  - upside threshold
  - downside threshold

  This makes the behavior easier to reason about, but also means the strategy is still closer to a research prototype than a full execution framework.

  Key practical features in `trade_async.py`:
  - asynchronous polling so headline handling and position clearing can run concurrently
  - duplicate protection so the same symbol is not repeatedly traded at once
  - basic market-hours awareness for choosing market versus limit-style order behavior
  - broker connection checks
  - local logging and JSONL trade event recording under `runtime/`
  - optional notification hooks through generic environment-based helpers

  Important trade-offs:
  - it assumes another process is writing good data into the `news` table
  - it trusts LLM output more than a production system probably should
  - it has only lightweight symbol-level safeguards, not full portfolio risk controls
  - it does not validate market impact, slippage, borrow, liquidity regime, or news-source quality beyond simple filters

- [`trading/ai_judge.py`](trading/ai_judge.py)
  OpenAI-backed helper for:
  - ticker extraction
  - signal classification
  - lightweight headline filtering
  
  `ai_judge.py` is the interpretation layer used by the trading loop. Conceptually, it turns free-form breaking-news text into structured trading fields that the rest of the system can act on.

  The basic idea is:
  - raw headline in
  - structured outputs out

  The file currently supports a few prompt modes, but the most important ones are:
  - `ticker_news`
    returns both:
    - the single most relevant US-listed ticker
    - a 1-to-5 directional score
  - `filter_news`
    decides whether a headline should be ignored because it looks like broad macro data or simple price-action commentary
  - `ticker`
    extracts only the ticker
  - `news_no_search`
    scores sentiment for a supplied ticker and headline

  The scoring convention is deliberately simple:
  - `1` very negative
  - `2` negative
  - `3` neutral
  - `4` positive
  - `5` very positive

  In `trade_async.py`, that score is then translated into an action. In the current version, the logic is intentionally strict:
  - `5` can map to `BUY`
  - `1` can map to `SELL`
  - everything else is ignored

  That matters because it means the LLM is not treated as a soft ranking model. It is treated as a gate that only allows a small subset of headlines to become actual trades.

  The "basic idea" behind `ai_judge.py` is not that the model predicts full future price paths. It only tries to answer two narrower questions:
  1. which ticker is most directly affected by this headline?
  2. is this headline strong enough and directional enough to justify an immediate reaction?

  There is also a small non-LLM filter, `news_filter_words`, that rejects some obviously unwanted headline categories such as certain macro or analyst-style headlines. This hybrid design is useful because:
  - simple bad cases are cheaper to reject with rules
  - more ambiguous cases are passed to the model

  In short, `ai_judge.py` is the repo's decision-normalization layer. It does not trade, manage positions, or read the database by itself. Its job is to make noisy text machine-actionable.

- [`trading/run.py`](trading/run.py)
  Simple market-hours wrapper that launches `trade_async.py`.

- [`trading/utils.py`](trading/utils.py)
  Generic notification, email, and JSONL helpers. No person-specific logic is included.

### `mispricing_detection`

Option/stock screening utilities.

- [`mispricing_detection/ibkr_option_stock_parallel_updated.py`](mispricing_detection/ibkr_option_stock_parallel_updated.py)
  Screens tickers using IBKR option quotes and external daily price data, then writes screening results inside the repo runtime folder.
  
  This script is a parallelized research screener for finding possible option/stock relative-value dislocations. The basic idea is not "predict the next big move from news." Instead, it asks a structural pricing question:
  
  given a stock price and a matched call/put pair at the same strike and expiry, does the implied forward relationship look unusually rich or cheap after rough execution costs?

  At a high level, it works like this:
  1. receive a universe of tickers
  2. fetch a recent stock reference price
  3. generate a grid of candidate strikes around that reference price
  4. choose several future expiries
  5. request stock, call, and put quotes from IBKR
  6. compute derived values from those quotes
  7. save all observations to CSV
  8. mark unusable or incomplete rows with explicit status fields

  The core financial intuition is related to put-call parity or synthetic-forward consistency. For a given strike and expiry:
  - call price minus put price plus strike gives a synthetic forward-like value
  - that synthetic value can then be compared against the stock
  - if the gap is large relative to rough execution cost, the pair may be interesting

  The screener is intentionally broad and mechanical. It is meant to produce candidates for further inspection, not automatically trade them. That is why the output includes:
  - raw quote fields
  - derived mid prices
  - status labels such as `ok`, `missing_data`, or `error`
  - derived profitability-style metrics

  Important implementation features:
  - uses `ProcessPoolExecutor` to screen multiple tickers in parallel
  - qualifies contracts through IBKR before requesting live quotes
  - records failures as rows instead of silently dropping them
  - writes both a full result file and a filtered `status == ok` file

  This design is useful because market data is messy. A screening system that only keeps "good" rows but throws away the rest can hide operational problems. Here, failed rows remain visible so you can tell whether a ticker failed because of missing contracts, quote gaps, permissions, or another error.

- [`mispricing_detection/graph_result.py`](mispricing_detection/graph_result.py)
  Produces a simple bar chart comparing estimated edge versus execution cost.

- [`mispricing_detection/filter_result.py`](mispricing_detection/filter_result.py)
  Filters screening result CSVs down to rows marked `status == "ok"`.

- [`mispricing_detection/run.py`](mispricing_detection/run.py)
  Orchestrates screening and graph generation from prepared ticker JSON inputs.

### `model_testing`

Utilities for evaluating or generating model outputs on headline datasets.

- [`model_testing/gpt_call.py`](model_testing/gpt_call.py)
  Minimal OpenAI helper for headline ticker/sentiment and filter evaluation.

- [`model_testing/gemini_call.py`](model_testing/gemini_call.py)
  Minimal Gemini helper.

- [`model_testing/parallel_call.py`](model_testing/parallel_call.py)
  Generic parallel execution helper.

- [`model_testing/test_parallel.py`](model_testing/test_parallel.py)
  Runs model inference over an input CSV containing a `content` column.

## What Is Not Included

This repository does not include:

- scrapers for X, WSJ, Benzinga, OCR feeds, or any other upstream ingestion source
- historical result CSVs
- synthetic test datasets
- notebooks
- old archived strategy experiments
- secrets or private user-specific integrations

The trading loop assumes some other process is already inserting rows into the local `news` table if you want live trading behavior.

## Runtime Data Policy

This repository is designed so that runtime artifacts remain local to the repo.

Examples:

- SQLite placeholder DB:
  [`runtime/news_database.db`](runtime/news_database.db)

- trading logs:
  `runtime/logs/<YYYY-MM-DD>/`

- mispricing outputs:
  `runtime/mispricing_detection/<YYYY-MM-DD>/`

No runtime output is intentionally directed to any external workspace `data`, `key`, or `logs` directory.

## Database Schema

The trading module expects a SQLite table named `news` with this shape:

```sql
CREATE TABLE IF NOT EXISTS news (
    id INTEGER PRIMARY KEY,
    source TEXT,
    special_symbol_0 TEXT,
    timestamp TEXT,
    timestamp_pulled TEXT,
    content TEXT,
    news_id TEXT,
    author TEXT,
    link TEXT UNIQUE,
    special_symbol_1 TEXT,
    special_symbol_2 TEXT,
    special_symbol_3 TEXT
);
```

The schema initializer lives in [`common/db.py`](common/db.py).

## Requirements

The exact dependency set depends on which module you want to run.

Common Python version:

- Python 3.10+

Likely Python packages:

- `openai`
- `google-genai`
- `ib-insync`
- `pandas`
- `numpy`
- `matplotlib`
- `tqdm`
- `massive`

If you only want the trading component, you do not need every package used by the mispricing or model-testing modules.

## Environment Variables

No secrets are stored in the repository. Credentials are expected via environment variables.

### Trading / Model Inference

- `OPENAI_API_KEY`
  Required for:
  - [`trading/ai_judge.py`](trading/ai_judge.py)
  - [`model_testing/gpt_call.py`](model_testing/gpt_call.py)

- `GEMINI_API_KEY`
  Required for:
  - [`model_testing/gemini_call.py`](model_testing/gemini_call.py)

### Mispricing Detection

- `MASSIVE_API_KEY`
  Required for:
  - [`mispricing_detection/ibkr_option_stock_parallel_updated.py`](mispricing_detection/ibkr_option_stock_parallel_updated.py)

### Optional Notifications

- `PUSHOVER_TOKEN`
- `PUSHOVER_USER`

These are optional. If unset, Pushover notifications are effectively disabled.

### Optional Email

- `SMTP_SERVER`
- `SMTP_PORT`
- `SMTP_USERNAME`
- `SMTP_PASSWORD`
- `SMTP_SENDER`

These are optional. If unset, email sending is effectively disabled.

## Quick Start

### 1. Clone the repository

```bash
git clone <your-repo-url>
cd news_trading_agent
```

### 2. Create and activate a virtual environment

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
python -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

Example:

```bash
pip install openai google-genai ib-insync pandas numpy matplotlib tqdm massive
```

### 4. Set environment variables

Windows PowerShell example:

```powershell
$env:OPENAI_API_KEY="..."
$env:GEMINI_API_KEY="..."
$env:MASSIVE_API_KEY="..."
```

### 5. Initialize or reuse the local DB

The repository already includes an empty placeholder DB. If you want to recreate it:

```powershell
@'
from pathlib import Path
from common.db import init_news_db
init_news_db(Path("runtime/news_database.db"))
'@ | python -
```

## Trading Workflow

### How it works

The trading pipeline in [`trading/trade_async.py`](trading/trade_async.py) roughly does this:

1. Connect to IBKR on `127.0.0.1:2048`.
2. Poll the local SQLite `news` table.
3. Apply lightweight rule-based headline filtering.
4. Ask the OpenAI model for:
   - affected ticker
   - directional rating
   - optional filter classification
5. Convert the rating into a trade action.
6. Submit a market or limit order through IBKR.
7. Track open positions in memory.
8. Exit positions based on:
   - fixed hold time
   - simple upside threshold
   - simple downside threshold

### Basic strategy idea

The basic strategy idea is:

- consume breaking headlines from a local news database
- map each headline to a single directly affected symbol
- decide whether the headline is strongly positive or strongly negative
- enter quickly
- exit mechanically rather than trying to "understand" the full post-news market evolution

This is a very specific style of event trading. It is trying to capture the first-order repricing effect of genuinely important new information. It is not trying to:

- forecast multi-day fundamentals
- build a diversified factor portfolio
- estimate fair value from balance sheets
- optimize across a large basket of simultaneously held names

The philosophy is closer to "fast interpretation plus simple execution" than to "deep forecasting plus long holding period."

### Why the LLM is used

The LLM is used because raw headlines are messy. A simple keyword system is often too brittle for cases like:

- mergers where the target and acquirer should be treated differently
- sector headlines that should map to an ETF instead of a single company
- ambiguous headlines where the relevant listed ticker is not obvious
- headlines that sound important but are actually stale or non-tradable

The prompts in `ai_judge.py` try to narrow this down into a structured answer that the trading code can use immediately.

### Why exits are simple

Exits are threshold-based because the primary uncertainty is usually at entry interpretation, not fine-grained position optimization. Once the headline has been classified and the trade is on, the code uses simple rules instead of adding another large layer of model complexity.

That keeps the system:

- easier to debug
- easier to reason about under time pressure
- less dependent on additional predictive layers

The downside is obvious: fixed thresholds are crude and will often leave money on the table or exit too early.

### Trading assumptions

This code assumes:

- another service is inserting new rows into the `news` SQLite table
- IBKR market data permissions are available
- IBKR order permissions are available
- the chosen prompts are appropriate for your use case
- you accept the risk of LLM-based classification errors

### Running the trading bot

Directly:

```bash
python trading/trade_async.py
```

Using the wrapper:

```bash
python trading/run.py
```

### Key trading parameters

Important constants are defined near the top of [`trading/trade_async.py`](trading/trade_async.py), including:

- `POLL_INTERVAL`
- `MAX_STOCK_HOLD_TIME`
- `SINGLE_TRADE_AMOUNT`
- `EXIT_UPSIDE_THRESHOLD`
- `EXIT_DOWNSIDE_THRESHOLD`
- `MODEL_NAME_SIGNAL`
- `MODEL_NAME_FILTER`
- `SHUTDOWN_HOUR`
- `SHUTDOWN_MINUTE`

You should review them before running anything live.

## Mispricing Detection Workflow

The mispricing module is built for screening tickers supplied through prepared JSON files.

### Basic idea

The basic idea behind mispricing detection here is to look for quote relationships that appear internally inconsistent or unusually wide after a rough cost adjustment.

Rather than asking "which stock will go up?", this module asks a more structural question:

- if I compare the stock price with a synthetic forward implied by call/put quotes, is the gap bigger than what normal execution frictions would justify?

That makes this module different from the news trading module:

- news trading is event-driven and narrative-driven
- mispricing detection is quote-driven and structure-driven

In practice, the script is a screening tool. It narrows a large search space into a smaller set of candidate situations that might deserve manual review, deeper modeling, or downstream automation.

### Derived metrics in plain language

Some of the output columns are easier to understand in words than in code:

- `call_mid`, `put_mid`, `stock_mid`
  represent midpoint estimates for the observed quotes

- `long_future_cost`
  approximates the cost of creating a synthetic forward-like exposure using options

- `profit`
  measures the rough gap between the stock and that synthetic relationship

- `return_rate`
  normalizes the gap relative to stock price

- `execution_cost_pct`
  is a rough estimate of how much quote spread friction might need to be paid

- `edge_pct`
  is the estimated size of the apparent dislocation

The graphing script then compares `edge_pct` and `execution_cost_pct` visually. The point is not to claim that every positive difference is tradable. The point is to quickly identify where the observed gap is large enough to investigate.

### Why parallel screening matters

Options data collection is slow if done serially. For each ticker, the script may inspect:

- multiple expiries
- many strikes
- three instruments per quote set:
  - stock
  - call
  - put

Parallelization is therefore a practical feature, not just an optimization. Without it, even moderate universes become cumbersome to scan during a live session.

### Expected inputs

`mispricing_detection/run.py` expects:

- `--ipo-file`
- `--gainers-file`

These files should contain lists of tickers or tuple-like records where the first item is the ticker.

Example:

```json
[
  ["NVDA", "manual"],
  ["AAPL", "manual"]
]
```

### Running the screener

```bash
python mispricing_detection/run.py --ipo-file ipo_tickers.json --gainers-file gainers.json
```

### What it outputs

Outputs are written under:

```text
runtime/mispricing_detection/<YYYY-MM-DD>/
```

Typical files:

- `screening_result.csv`
- `screening_result_filtered.csv`
- `mispricing_result.png`

### Screening approach

At a high level, the screener:

- retrieves a recent daily stock close using Massive
- generates candidate strikes
- queries stock, call, and put quotes from IBKR
- computes a rough forward-implied edge
- filters to quotes marked usable
- optionally graphs edge versus estimated execution cost

This is a research utility, not a validated arbitrage engine.

## Model Testing Workflow

The model-testing module is intended for batch inference over a CSV.

### Expected input format

Input CSV must contain a `content` column.

Example:

```csv
content
Microsoft acquires cybersecurity startup for $1.2B
Nvidia unveils next-generation AI accelerator
```

### Running model tests

```bash
python model_testing/test_parallel.py input.csv output.csv --max-workers 10
```

### Output columns

The script appends fields such as:

- `ai_output`
- `ai_filter_output`
- `signal_ai`
- `ticker_ai`
- `filter_ai`
- `latency_signal`
- `latency_filter`

## Open-Source Safety Notes

This repository has been cleaned so that it does not include:

- personal names in code paths or notifier functions
- personal email addresses
- hard-coded API keys
- hard-coded passwords
- hard-coded tokens
- external dataset copies
- copied logs from prior runs

What remains are only generic environment variable names used to supply credentials at runtime.

## Known Limitations

- The trading module does not include a news ingestion pipeline.
- The placeholder SQLite DB is empty.
- The LLM prompts are simple and may not be robust enough for production use.
- The trading logic uses basic thresholds and does not include sophisticated portfolio controls.
- The mispricing screener depends on live market access and third-party data.
- No packaging, CI, or test suite is included in this repo snapshot.

## Suggested Next Steps

If you plan to publish or maintain this repository, useful follow-up work would be:

1. Add a `requirements.txt` or `pyproject.toml`.
2. Add a `.gitignore` for `runtime/`, `.venv/`, and cache files.
3. Add a `.env.example` documenting expected environment variables.
4. Add unit tests for the non-IBKR, non-network components.
5. Add an ingestion adapter interface if you want the repo to be runnable end-to-end.
6. Add stronger safety controls before any live trading use.

## Disclaimer

This repository is provided for research and engineering purposes only. It is not investment advice, not a recommendation to trade, and not a promise of profitability. Running live trading code with LLM-based decisions and broker connectivity can result in losses, unintended orders, or operational failures. Review all logic carefully before using it with real capital.
