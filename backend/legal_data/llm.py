"""Optional LLM, via any OpenAI-compatible chat completions endpoint.

Works with Groq, Gemini (OpenAI endpoint), OpenRouter, OpenAI or a local
Ollama: set LLM_BASE_URL (and LLM_API_KEY / LLM_MODEL). When LLM_BASE_URL is
unset or a call fails, ``chat_json`` returns None and callers fall back to
heuristics, so the pipeline always runs.
"""

import json

import httpx

from .config import get_settings


def enabled() -> bool:
    return get_settings().llm_base_url is not None


def chat_json(system: str, user: str, timeout: float = 60.0) -> dict | None:
    s = get_settings()
    if not s.llm_base_url:
        return None
    headers = {"Authorization": f"Bearer {s.llm_api_key}"} if s.llm_api_key else {}
    body = {
        "model": s.llm_model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    try:
        r = httpx.post(f"{s.llm_base_url}/chat/completions", json=body, headers=headers, timeout=timeout)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        start, end = content.find("{"), content.rfind("}")  # some models wrap JSON in prose or fences
        return json.loads(content[start : end + 1])
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None
