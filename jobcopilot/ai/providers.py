"""Provider adapters. Each turns (system, user) into text via one HTTP call. Keys come from environment variables only."""

from __future__ import annotations

import time

import httpx

from .router import Provider, ProviderError, RateLimited

MAX_WAIT = 60  # seconds: a 429 asking for a short wait is a per-minute limit, not a spent day
_sleep = time.sleep


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers.get("retry-after", ""))
    except ValueError:
        return None


def _post(client: httpx.Client, url: str, headers: dict, body: dict) -> dict:
    # Groq's retry-after says when some tokens free up, not when a whole batch fits, so each wait grows.
    for attempt in range(5):
        resp = client.post(url, headers=headers, json=body, timeout=60)
        wait = _retry_after(resp) if resp.status_code == 429 else None
        if wait is None or wait > MAX_WAIT or attempt == 4:
            break
        _sleep(min(MAX_WAIT, max(wait + 1, 15 * (attempt + 1))))
    if resp.status_code == 429:
        raise RateLimited(f"{url} retry-after {resp.headers.get('retry-after')}: {resp.text[:200]}")
    if resp.status_code >= 400:
        raise ProviderError(f"{url} HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json()


def _openai_style(url: str, key: str, model: str):
    def call(client: httpx.Client, system: str, user: str) -> str:
        data = _post(client, url, {"Authorization": f"Bearer {key}"}, {
            "model": model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        return data["choices"][0]["message"]["content"]
    return call


def _gemini(key: str, model: str):
    def call(client: httpx.Client, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        data = _post(client, url, {"x-goog-api-key": key}, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
        return data["candidates"][0]["content"]["parts"][0]["text"]
    return call


def _cloudflare(account: str, token: str, model: str):
    def call(client: httpx.Client, system: str, user: str) -> str:
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
        data = _post(client, url, {"Authorization": f"Bearer {token}"}, {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        return data["result"]["response"]
    return call


# name -> (rung, model, daily request limit). Limits are community-measured (ARCH 6) and change without notice.
# Groq: models and limits read from Groq's model list and x-ratelimit headers on 18 Nov 2026 (the Llama models
# were retired; each model allows 1,000 requests a day and 8,000 tokens a minute on the free plan). gpt-oss-120b
# takes the batched triage: qwen3.8-27b refused batches as "too large" on output tokens per minute (limit 1,000).
LIMITS = {
    "groq-oss": (1, "openai/gpt-oss-120b", 1_000),
    "gemini-flash-lite": (1, "gemini-flash-lite-latest", 450),
    "cloudflare": (1, "@cf/meta/llama-3.1-8b-instruct", 400),
    "openrouter": (1, "meta-llama/llama-3.3-70b-instruct:free", 45),
    "gemini-flash": (2, "gemini-flash-latest", 18),
    "groq-qwen": (2, "qwen/qwen3.8-27b", 1_000),
}


def from_env(env) -> list[Provider]:
    """Providers whose keys are present, in rung order. A missing key skips that provider silently."""
    out: list[Provider] = []
    g, gem, orr = env.get("GROQ_API_KEY"), env.get("GEMINI_API_KEY"), env.get("OPENROUTER_API_KEY")
    cf_acc, cf_tok = env.get("CLOUDFLARE_ACCOUNT_ID"), env.get("CLOUDFLARE_API_TOKEN")
    groq_url = "https://api.groq.com/openai/v1/chat/completions"
    makers = {
        "groq-oss": g and _openai_style(groq_url, g, LIMITS["groq-oss"][1]),
        "gemini-flash-lite": gem and _gemini(gem, LIMITS["gemini-flash-lite"][1]),
        "cloudflare": cf_acc and cf_tok and _cloudflare(cf_acc, cf_tok, LIMITS["cloudflare"][1]),
        "openrouter": orr and _openai_style("https://openrouter.ai/api/v1/chat/completions", orr, LIMITS["openrouter"][1]),
        "gemini-flash": gem and _gemini(gem, LIMITS["gemini-flash"][1]),
        "groq-qwen": g and _openai_style(groq_url, g, LIMITS["groq-qwen"][1]),
    }
    for name, call in makers.items():
        if call:
            rung, _, limit = LIMITS[name]
            out.append(Provider(name, rung, limit, call))
    return out
