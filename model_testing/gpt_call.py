from __future__ import annotations

import os
import re
import time

from openai import OpenAI


def extract_string(text: str) -> list[str]:
    matches = re.findall(r"\*\*\*(.*?)\*\*\*", text)
    return matches[-2:] if matches else []


def _client() -> OpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")
    return OpenAI(api_key=api_key)


def gpt_inference(input_type: str, ticker: str, content: str, news_post_time: str, model_name: str):
    start = time.perf_counter()

    if input_type == "ticker_news":
        prompt = f"""
Identify the single most directly affected US-listed ticker for this headline and assign a 1-5 sentiment score.
Output exactly:
***<TICKER>***, ***<rating>***

Headline:
{content}
"""
    elif input_type == "filter_news":
        prompt = f"""
Output ***True*** only if this is straightforward US macro data or pure past price movement.
Otherwise output ***False***.

Headline:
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
    return output, extract_string(output), time.perf_counter() - start
