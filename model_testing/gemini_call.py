from __future__ import annotations

import os

from google import genai


def gemini_call(prompt: str, model: str = "gemini-3-flash-preview") -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(model=model, contents=prompt)
    return response.text
