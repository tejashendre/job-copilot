"""AI router (slice 3.1). Everything is mocked: no network, no keys."""

import json
from datetime import date

import httpx
import respx

from jobcopilot.ai import AllQuotasSpent, Provider, Router
from jobcopilot.ai import providers
from jobcopilot.ai.router import Ledger, ProviderError, RateLimited, validate

SCHEMA = {"type": "object", "required": ["verdict"], "properties": {"verdict": {"type": "string", "enum": ["PROVEN", "HARD-MISSING"]}}}
OK = json.dumps({"verdict": "PROVEN"})


def fake(replies, calls):
    it = iter(replies)

    def call(client, system, user):
        calls.append(user)
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    return call


def test_validate():
    assert validate({"verdict": "PROVEN"}, SCHEMA)
    assert not validate({"verdict": "MAYBE"}, SCHEMA)
    assert not validate({}, SCHEMA)
    assert not validate(True, {"type": "number"})


def test_retry_once_then_next_provider():
    a, b = [], []
    r = Router([Provider("a", 1, 100, fake(["not json", "{}"], a)), Provider("b", 1, 100, fake([OK], b))])
    assert r.ask("s", "u", SCHEMA, rung=1) == {"verdict": "PROVEN"}
    assert len(a) == 2 and "not valid JSON" in a[1] and len(b) == 1


def test_retry_succeeds_on_same_provider():
    a = []
    r = Router([Provider("a", 1, 100, fake(["oops", OK], a))])
    assert r.ask("s", "u", SCHEMA, rung=1)["verdict"] == "PROVEN"
    assert len(a) == 2


def test_rate_limit_marks_provider_spent_and_fails_over():
    a, b = [], []
    ledger = Ledger(None)
    r = Router([Provider("a", 1, 100, fake([RateLimited("x")], a)), Provider("b", 1, 100, fake([OK, OK], b))], ledger=ledger)
    r.ask("s", "u1", SCHEMA, rung=1)
    r.ask("s", "u2", SCHEMA, rung=1)
    assert len(a) == 1 and len(b) == 2  # a is not tried again today


def test_failover_before_limit_uses_reserve():
    a, b = [], []
    ledger = Ledger(None)
    r = Router([Provider("a", 1, 20, fake([OK] * 30, a)), Provider("b", 1, 100, fake([OK] * 30, b))], ledger=ledger, reserve=0.5)
    for i in range(15):
        r.ask("s", str(i), SCHEMA, rung=1)
    assert len(a) == 10 and len(b) == 5  # a stops at 50% of its 20


def test_all_quotas_spent_raises_and_other_rungs_untouched():
    r = Router([Provider("a", 1, 0, fake([], [])), Provider("c", 2, 10, fake([OK], []))])
    try:
        r.ask("s", "u", SCHEMA, rung=1)
        assert False
    except AllQuotasSpent:
        pass
    assert r.ask("s", "u", SCHEMA, rung=2)["verdict"] == "PROVEN"


def test_provider_error_moves_on():
    r = Router([Provider("a", 1, 100, fake([ProviderError("500")], [])), Provider("b", 1, 100, fake([OK], []))])
    assert r.ask("s", "u", SCHEMA, rung=1)["verdict"] == "PROVEN"


def test_cache_by_key_persists(tmp_path):
    calls = []
    path = tmp_path / "ai_cache.jsonl"
    r = Router([Provider("a", 1, 100, fake([OK], calls))], cache_path=path)
    r.ask("s", "u", SCHEMA, rung=1, key="job1")
    r.ask("s", "u", SCHEMA, rung=1, key="job1")
    assert len(calls) == 1
    r2 = Router([], cache_path=path)  # a new run reads the cache from disk, no provider needed
    assert r2.ask("s", "u", SCHEMA, rung=1, key="job1")["verdict"] == "PROVEN"


def test_ledger_resets_each_day(tmp_path):
    path = tmp_path / "ledger.json"
    Ledger(path, today=lambda: date(2026, 11, 1)).add("a", 7)
    assert Ledger(path, today=lambda: date(2026, 11, 1)).used("a") == 7
    assert Ledger(path, today=lambda: date(2026, 11, 2)).used("a") == 0


def test_batching_and_cache():
    seen = []

    def call(client, system, user):
        rows = json.loads(user)
        seen.append(len(rows))
        return json.dumps([{"id": x["id"], "verdict": "PROVEN"} for x in rows])
    r = Router([Provider("a", 1, 100, call)])
    items = [(f"h{i}", "req") for i in range(10)]
    out = r.ask_batch("s", items, SCHEMA, rung=1, batch_size=4)
    assert len(out) == 10 and seen == [4, 4, 2]
    r.ask_batch("s", items, SCHEMA, rung=1, batch_size=4)
    assert seen == [4, 4, 2]  # second pass fully cached


def test_batch_leaves_unanswered_jobs_for_next_run():
    r = Router([Provider("a", 1, 0, fake([], []))])
    assert r.ask_batch("s", [("h1", "t")], SCHEMA, rung=1) == {}


def test_providers_from_env_skips_missing_keys():
    assert providers.from_env({}) == []
    names = [p.name for p in providers.from_env({"GROQ_API_KEY": "k"})]
    assert names == ["groq-8b", "groq-70b"]
    full = {"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k", "OPENROUTER_API_KEY": "k", "CLOUDFLARE_ACCOUNT_ID": "a", "CLOUDFLARE_API_TOKEN": "t"}
    assert len(providers.from_env(full)) == 6
    assert not any("mistral" in p.name for p in providers.from_env(full))


@respx.mock
def test_adapters_parse_responses_and_map_429():
    groq = respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": OK}}]}))
    gem = respx.post(url__regex=r"https://generativelanguage\.googleapis\.com/.*").mock(
        return_value=httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": OK}]}}]}))
    cf = respx.post(url__regex=r"https://api\.cloudflare\.com/.*").mock(
        return_value=httpx.Response(200, json={"result": {"response": OK}}))
    orr = respx.post("https://openrouter.ai/api/v1/chat/completions").mock(return_value=httpx.Response(429))
    env = {"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k", "OPENROUTER_API_KEY": "k", "CLOUDFLARE_ACCOUNT_ID": "a", "CLOUDFLARE_API_TOKEN": "t"}
    by = {p.name: p for p in providers.from_env(env)}
    with httpx.Client() as c:
        for name in ("groq-8b", "gemini-flash-lite", "cloudflare"):
            assert by[name].call(c, "s", "u") == OK
        try:
            by["openrouter"].call(c, "s", "u")
            assert False
        except RateLimited:
            pass
    assert groq.called and gem.called and cf.called and orr.called
    assert groq.calls[0].request.headers["authorization"] == "Bearer k"
