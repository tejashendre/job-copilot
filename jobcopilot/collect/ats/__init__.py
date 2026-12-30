"""One adapter per ATS. Each module exposes `fetch(board, client=None) -> list[Job]` and raises
`BoardError` on any failure: an empty list always means a successful read of an empty board."""

from __future__ import annotations

import httpx

from jobcopilot.collect.ats import (
    ashby,
    bamboohr,
    breezy,
    greenhouse,
    lever,
    personio,
    pinpoint,
    recruitee,
    rippling,
    smartrecruiters,
    teamtailor,
    workable,
    workday,
)
from jobcopilot.collect.common import BoardError
from jobcopilot.models import Job

ADAPTERS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    "workable": workable.fetch,
    "smartrecruiters": smartrecruiters.fetch,
    "recruitee": recruitee.fetch,
    "personio": personio.fetch,
    "teamtailor": teamtailor.fetch,
    "workday": workday.fetch,
    "pinpoint": pinpoint.fetch,
    "bamboohr": bamboohr.fetch,
    "breezy": breezy.fetch,
    "rippling": rippling.fetch,
}


def fetch(ats: str, board: str, client: httpx.Client | None = None) -> list[Job]:
    try:
        adapter = ADAPTERS[ats]
    except KeyError:
        raise BoardError(f"no adapter for ats {ats!r}") from None
    return adapter(board, client=client)


__all__ = ["ADAPTERS", "BoardError", "fetch"]
