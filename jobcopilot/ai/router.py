"""Quota-aware router: failover before a limit, schema-checked JSON with one retry, results cached by job hash."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

CallFn = Callable[..., str]  # (client, system, user) -> text
BATCH_REPLY = '\n\nReply with one JSON object {"items": [...]} holding one entry per input id, and nothing else.'


class ProviderError(Exception):
    pass


class RateLimited(ProviderError):
    pass


class AllQuotasSpent(Exception):
    """Every provider on the rung is out of quota: the job waits for the next run."""


@dataclass
class Provider:
    name: str
    rung: int
    daily_limit: int
    call: CallFn


def job_hash(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def validate(obj, schema: dict) -> bool:
    """Minimal schema check: {"type": object|array|string|number|boolean, "required": [...], "properties": {...}, "items": {...}, "enum": [...]}."""
    kind = schema.get("type")
    checks = {"object": dict, "array": list, "string": str, "boolean": bool}
    if kind == "number":
        ok = isinstance(obj, (int, float)) and not isinstance(obj, bool)
    elif kind in checks:
        ok = isinstance(obj, checks[kind]) and not (kind != "boolean" and isinstance(obj, bool))
    else:
        ok = True
    if not ok or ("enum" in schema and obj not in schema["enum"]):
        return False
    if kind == "object":
        if any(k not in obj for k in schema.get("required", [])):
            return False
        return all(validate(obj[k], s) for k, s in schema.get("properties", {}).items() if k in obj)
    if kind == "array" and "items" in schema:
        return all(validate(x, schema["items"]) for x in obj)
    return True


class Ledger:
    """Requests used per provider per UTC day, stored in a small JSON file."""

    def __init__(self, path: Path | None, today=date.today):
        self.path, self.today, self.counts = path, today, {}
        if path and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("day") == today().isoformat():
                    self.counts = dict(data.get("used", {}))
            except (OSError, ValueError):
                pass

    def used(self, name: str) -> int:
        return self.counts.get(name, 0)

    def add(self, name: str, n: int = 1) -> None:
        self.counts[name] = self.used(name) + n
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"day": self.today().isoformat(), "used": self.counts}), encoding="utf-8")


class Router:
    """Providers are tried in order within a rung. A provider at `reserve` (fraction of its limit left unused) is skipped: failover before the limit."""

    def __init__(self, providers: list[Provider], *, client=None, ledger: Ledger | None = None,
                 cache_path: Path | None = None, reserve: float = 0.05):
        self.providers, self.client, self.ledger = providers, client, ledger or Ledger(None)
        self.reserve, self.cache_path, self.cache = reserve, cache_path, {}
        self.errors: dict[str, str] = {}  # provider -> last failure this run, so a run that answers nothing says why
        if cache_path and cache_path.exists():
            for line in cache_path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    self.cache[row["key"]] = row["value"]
                except (ValueError, KeyError):
                    continue

    def _has_room(self, p: Provider) -> bool:
        return self.ledger.used(p.name) < int(p.daily_limit * (1 - self.reserve))

    def _remember(self, key: str, value) -> None:
        self.cache[key] = value
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.cache_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"key": key, "value": value}) + "\n")

    def ask(self, system: str, user: str, schema: dict, *, rung: int, key: str | None = None):
        """Return schema-valid JSON for the prompt, from the cache if `key` was seen. Raises AllQuotasSpent when no provider on `rung` can answer."""
        if key is not None and key in self.cache:
            return self.cache[key]
        for p in (p for p in self.providers if p.rung == rung):
            if not self._has_room(p):
                continue
            prompt = user
            for _attempt in range(2):  # one retry on invalid JSON, then the next provider
                try:
                    text = p.call(self.client, system, prompt)
                except RateLimited as e:
                    self.ledger.add(p.name, p.daily_limit)  # provider says it is out: stop using it today
                    self.errors[p.name] = f"rate limited: {e}"
                    break
                except ProviderError as e:
                    self.ledger.add(p.name)
                    self.errors[p.name] = str(e)
                    break
                self.ledger.add(p.name)
                try:
                    obj = json.loads(text)
                except ValueError:
                    obj = None
                if obj is not None and validate(obj, schema):
                    if key is not None:
                        self._remember(key, obj)
                    return obj
                prompt = user + "\n\nYour last reply was not valid JSON for the schema. Reply with JSON only."
            else:
                self.errors[p.name] = "two replies that did not match the schema"
        raise AllQuotasSpent(f"rung {rung}")

    def ask_batch(self, system: str, items: list[tuple[str, str]], item_schema: dict, *, rung: int, batch_size: int = 8):
        """Batch many (job_hash, requirements_text) pairs into few calls. Cached items cost nothing.
        Returns {job_hash: result}; items left out (quotas spent) simply wait for the next run."""
        results, pending = {}, []
        for h, text in items:
            if h in self.cache:
                results[h] = self.cache[h]
            else:
                pending.append((h, text))
        # JSON mode (Groq, OpenRouter) can only return an object, so a batch reply is {"items": [...]}.
        row_schema = {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}
        schema = {"type": "object", "required": ["items"], "properties": {"items": {"type": "array", "items": row_schema}}}
        for i in range(0, len(pending), batch_size):
            chunk = pending[i:i + batch_size]
            user = json.dumps([{"id": h, "text": t} for h, t in chunk]) + BATCH_REPLY
            try:
                out = self.ask(system, user, schema, rung=rung)["items"]
            except AllQuotasSpent:
                break
            wanted = {h for h, _ in chunk}
            for row in out:
                if row["id"] in wanted and validate(row, item_schema):
                    results[row["id"]] = row
                    self._remember(row["id"], row)
        return results
