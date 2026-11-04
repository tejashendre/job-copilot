"""Provider adapters. Each turns (system, user) into text via one HTTP call. Keys come from environment variables only."""

from __future__ import annotations

import httpx

from .router import Provider, ProviderError, RateLimited


def _post(client: httpx.Client, url: str, headers: dict, body: dict) -> dict:
    resp = client.post(url, headers=headers, json=body, timeout=60)
    if resp.status_code == 429:
        raise RateLimited(url)
    if resp.status_code >= 400:
        raise ProviderError(f"{url} HTTP {resp.status_code}")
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
LIMITS = {
    "groq-8b": (1, "llama-3.1-8b-instant", 14_000),
    "gemini-flash-lite": (1, "gemini-flash-lite-latest", 450),
    "cloudflare": (1, "@cf/meta/llama-3.1-8b-instruct", 400),
    "openrouter": (1, "meta-llama/llama-3.3-70b-instruct:free", 45),
    "gemini-flash": (2, "gemini-flash-latest", 18),
    "groq-70b": (2, "llama-3.3-70b-versatile", 900),
}


def from_env(env) -> list[Provider]:
    """Providers whose keys are present, in rung order. A missing key skips that provider silently."""
    out: list[Provider] = []
    g, gem, orr = env.get("GROQ_API_KEY"), env.get("GEMINI_API_KEY"), env.get("OPENROUTER_API_KEY")
    cf_acc, cf_tok = env.get("CLOUDFLARE_ACCOUNT_ID"), env.get("CLOUDFLARE_API_TOKEN")
    groq_url = "https://api.groq.com/openai/v1/chat/completions"
    makers = {
        "groq-8b": g and _openai_style(groq_url, g, LIMITS["groq-8b"][1]),
        "gemini-flash-lite": gem and _gemini(gem, LIMITS["gemini-flash-lite"][1]),
        "cloudflare": cf_acc and cf_tok and _cloudflare(cf_acc, cf_tok, LIMITS["cloudflare"][1]),
        "openrouter": orr and _openai_style("https://openrouter.ai/api/v1/chat/completions", orr, LIMITS["openrouter"][1]),
        "gemini-flash": gem and _gemini(gem, LIMITS["gemini-flash"][1]),
        "groq-70b": g and _openai_style(groq_url, g, LIMITS["groq-70b"][1]),
    }
    for name, call in makers.items():
        if call:
            rung, _, limit = LIMITS[name]
            out.append(Provider(name, rung, limit, call))
    return out
