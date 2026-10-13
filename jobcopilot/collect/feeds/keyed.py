"""Shared pieces for the keyed feeds: keys come from environment variables only. A missing key means the
feed is skipped and reported (never an error): `MissingKey` is deliberately not a `BoardError`."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

import httpx

from jobcopilot.collect.common import BoardError, TIMEOUT, USER_AGENT


class MissingKey(Exception):
    """A required environment variable is absent or empty: skip the feed and say so in run health."""

    def __init__(self, feed: str, names: list[str]) -> None:
        super().__init__(f"{feed}: missing {', '.join(names)}")
        self.feed = feed
        self.names = names


def require(feed: str, names: list[str], env: Mapping[str, str] | None = None) -> dict[str, str]:
    env = os.environ if env is None else env
    values = {n: (env.get(n) or "").strip() for n in names}
    missing = [n for n, v in values.items() if not v]
    if missing:
        raise MissingKey(feed, missing)
    return values


def request(method: str, url: str, *, client: httpx.Client | None = None, ok: tuple[int, ...] = (200,),
            **kwargs) -> httpx.Response:
    """One HTTP call with the project User-Agent. Any status outside `ok` raises BoardError."""
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **kwargs.pop("headers", {})}
    try:
        resp = client.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise BoardError(f"request failed: {type(exc).__name__}", retryable=True) from exc
    finally:
        if own:
            client.close()
    if resp.status_code not in ok:
        raise BoardError(f"HTTP {resp.status_code} from {url.split('?')[0]}",
                         retryable=resp.status_code == 429 or resp.status_code >= 500)
    return resp


def json_body(resp: httpx.Response, feed: str):
    try:
        return resp.json()
    except ValueError as exc:
        raise BoardError(f"{feed}: invalid JSON") from exc


@dataclass
class KeyedResult:
    jobs: list = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)   # "feed: missing NAME" -> run health, not an error
    failed: list[str] = field(default_factory=list)    # "feed: reason"
    ok: list[str] = field(default_factory=list)
