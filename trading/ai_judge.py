from __future__ import annotations

import os
import re
import time

from openai import OpenAI


def _client() -> OpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")
    return OpenAI(api_key=api_key)


def news_filter_words(content: str) -> bool:
    filtered_list = [
        "Fed", "FED", "fed", "Earning", "earning", "EARNING", "Economic", "economic", "ECONOMIC",
        "Inflation", "INFLATION", "inflation", "price target", "Price Target", "PRICE TARGET",
        "PMI", "Pmi", "pmi", "POWELL", "Powell", "powell", "TREASURY", "Treasury", "treasury",
        "BESSENT", "Bessent", "S&P 500", "s&p 500", "Nasdaq 100", "NASDAQ 100",
        "Analyst", "analyst", "ANALYST", "10-Year Yield", "10-YEAR YIELD",
    ]
    return any(word in content for word in filtered_list)


def extract_string(text: str) -> list[str]:
    matches = re.findall(r"\*\*\*(.*?)\*\*\*", text)
    return matches[-2:] if matches else []


def gpt_inference(input_type: str, ticker: str, content: str, news_post_time: str, model_name: str):
    start = time.perf_counter()

    if input_type == "ticker_news":
        prompt = f"""
You are an expert market-analysis model specializing in identifying tradable news.

Task 1:
Given the news headline, identify the single publicly traded company or ETF in the US market most directly affected.
Return ***UNKNOWN*** if there is no clear tradable US ticker.

Task 2:
Rate the headline for that ticker:
1 very negative
2 negative
3 neutral
4 positive
5 very positive

If the ticker is UNKNOWN, rating must be 3.

Output exactly:
***<TICKER>***, ***<rating>***

News headline:
{content}
"""
    elif input_type == "filter_news":
        prompt = f"""
Output ***True*** only if the headline is plainly about US macro data or past price movement and nothing else.
Otherwise output ***False***.

News: {content}
"""
    elif input_type == "news_no_search":
        prompt = f"""
You are evaluating whether a fresh headline is positive, negative, or neutral for a ticker.

Ticker:
{ticker}

News headline:
{content}

After brief reasoning, output ***<rating>*** where rating is 1-5 and neutral is 3.
"""
    elif input_type == "ticker":
        prompt = f"""
Given this news headline, output the single most directly affected US-listed ticker.
If unclear, output ***UNKNOWN***.

Format:
***TICKER***

News:
{content}
"""
    else:
        raise ValueError(f"Unsupported input_type: {input_type}")

    response = _client().chat.completions.create(
        model=model_name,
        messages=[
            {"role": "system", "content": "You are a stock specialist."},
            {"role": "user", "content": prompt},
        ],
        top_p=1.0,
        frequency_penalty=0.0,
        presence_penalty=0.0,
        seed=42,
    )
    output = response.choices[0].message.content or ""
    extracted = extract_string(output)
    latency = time.perf_counter() - start
    return output, extracted, latency
