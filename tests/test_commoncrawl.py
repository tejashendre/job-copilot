"""Offline tests for Common Crawl discovery: token extraction, index bisection over range requests,
resumable harvest, live verification verdicts and the end-to-end registry merge."""

from __future__ import annotations

import gzip
import re
from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.models import Company
from jobcopilot.registry import commoncrawl as cc
from jobcopilot.registry.store import read_companies, write_companies

FIX = Path(__file__).parent / "fixtures"
CDX_LINES = (FIX / "commoncrawl" / "cdx_sample.txt").read_text(encoding="utf-8").splitlines()
LEVER = (FIX / "ats" / "lever_spotify.json").read_bytes()
CRAWL = "CC-MAIN-2099-01"
BASE = f"https://data.commoncrawl.org/cc-index/collections/{CRAWL}/indexes/"


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(cc, "PAUSE", 0)
    monkeypatch.setattr(cc, "CHUNK", 64)  # small probes so the bisection really runs on a small file


def fake_crawl(lines: list[str], per_block: int = 2, filler: int = 40) -> dict[str, bytes]:
    """A crawl index in the real layout: sorted CDX lines in gzip blocks, one cluster.idx line per block.
    Filler keys before and after the fixture lines make cluster.idx long enough to bisect."""
    lines = sorted(lines + [f"aaa,filler{i:03d})/ 20990101000000 {{\"url\": \"http://f{i}.aaa/\"}}" for i in range(filler)]
                   + [f"zzz,filler{i:03d})/ 20990101000000 {{\"url\": \"http://f{i}.zzz/\"}}" for i in range(filler)])
    shard, idx = b"", []
    for n, i in enumerate(range(0, len(lines), per_block)):
        block = gzip.compress(("\n".join(lines[i:i + per_block]) + "\n").encode("utf-8"))
        idx.append(f"{' '.join(lines[i].split(' ', 2)[:2])}\tcdx-00000.gz\t{len(shard)}\t{len(block)}\t{n + 1}")
        shard += block
    return {"cluster.idx": ("\n".join(idx) + "\n").encode("utf-8"), "cdx-00000.gz": shard}


def mount(files: dict[str, bytes], hits: list[str] | None = None, fail_first: int = 0):
    """Serve `files` under BASE with HTTP range support; the first `fail_first` requests are throttled
    the two ways Common Crawl does it (S3 503 SlowDown, CloudFront 403)."""
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        name = str(request.url).rsplit("/", 1)[1]
        if hits is not None:
            hits.append(f"{request.method} {name}")
        if state["n"] <= fail_first:
            return httpx.Response(503 if state["n"] % 2 else 403)
        body = files[name]
        if request.method != "GET":
            return httpx.Response(405)  # the reader only ever sends GET
        m = re.match(r"bytes=(\d+)-(\d+)", request.headers.get("range", ""))
        if not m:
            return httpx.Response(200, content=body)
        a, b = int(m.group(1)), int(m.group(2))
        return httpx.Response(206, content=body[a:b + 1], headers={"content-range": f"bytes {a}-{b}/{len(body)}"})

    respx.route(url__startswith=BASE).mock(side_effect=handler)


def test_surt_prefixes():
    assert cc.Pattern("lever", "jobs.lever.co").surt == "co,lever,jobs)/"
    assert cc.Pattern("recruitee", "*.recruitee.com").surt == "com,recruitee,"
    assert cc.Pattern("personio", "*.jobs.personio.de").surt == "de,personio,jobs,"
    assert {p.ats for p in cc.PATTERNS} == {"greenhouse", "lever", "ashby", "workable", "smartrecruiters",
                                            "recruitee", "personio", "teamtailor", "workday",
                                            "bamboohr", "breezy", "pinpoint", "rippling"}


@pytest.mark.parametrize("host,url,token", [
    ("job-boards.greenhouse.io", "https://job-boards.greenhouse.io/datadog/jobs/123", "datadog"),
    ("boards.greenhouse.io", "https://boards.greenhouse.io/embed/job_board?for=sumup&b=x", "sumup"),
    ("boards.greenhouse.io", "https://boards.greenhouse.io/embed/job_app", ""),
    ("jobs.lever.co", "https://jobs.lever.co/malt/abc-def/apply", "malt"),
    ("jobs.lever.co", "https://jobs.lever.co/robots.txt", ""),
    ("jobs.lever.co", "https://jobs.lever.co/", ""),
    ("jobs.ashbyhq.com", "https://jobs.ashbyhq.com/mistral.ai/1b2c", "mistral.ai"),
    ("jobs.ashbyhq.com", "https://jobs.ashbyhq.com/Pigment%20Tech", ""),  # space: not a board token
    ("apply.workable.com", "https://apply.workable.com/j/ABC123", ""),
    ("apply.workable.com", "https://apply.workable.com/blueground/j/ABC123/", "blueground"),
    ("jobs.smartrecruiters.com", "https://jobs.smartrecruiters.com/Lesaffre/7438", "Lesaffre"),
    ("jobs.smartrecruiters.com", "https://jobs.smartrecruiters.com/oneclick-ui/company/x", ""),
    ("*.recruitee.com", "https://bunq.recruitee.com/o/backend", "bunq"),
    ("*.recruitee.com", "https://www.recruitee.com/", ""),
    ("*.jobs.personio.de", "https://acme-gmbh.jobs.personio.de/job/1", "acme-gmbh"),
    ("*.jobs.personio.com", "https://acme.jobs.personio.com/", "acme"),
    ("*.teamtailor.com", "https://tibber.teamtailor.com/jobs", "tibber"),
    ("*.teamtailor.com", "https://career.teamtailor.com/", ""),
    ("jobs.lever.co", "https://jobs.eu.lever.co/malt", ""),  # other host
])
def test_extract_token(host, url, token):
    ats = next(p.ats for p in cc.PATTERNS if p.host == host)
    assert cc.extract_token(cc.Pattern(ats, host), url) == token


def test_blocks_bisects_and_reads_only_the_prefix_blocks():
    files = fake_crawl(CDX_LINES)
    hits: list[str] = []
    with httpx.Client() as client, respx.mock:
        mount(files, hits)
        index = cc.CrawlIndex(CRAWL, client)
        for p in cc.PATTERNS:
            expected = [ln for ln in CDX_LINES if ln.startswith(p.surt)]
            urls = [u for b in index.blocks(p.surt) for u in index.urls(b, p.surt)]
            assert len(urls) == len(expected), p.host
        assert not [u for b in index.blocks("nothing,here)/") for u in index.urls(b, "nothing,here)/")]
    # only the blocks under each prefix are downloaded, never the whole shard
    assert hits.count("GET cdx-00000.gz") < len(files["cluster.idx"].splitlines())


def test_fixture_covers_several_ats_hosts():
    hosts = {p.host for p in cc.PATTERNS if any(ln.startswith(p.surt) for ln in CDX_LINES)}
    assert len(hosts) >= 4


def test_throttled_index_is_retried_with_backoff():
    files = fake_crawl(CDX_LINES)
    with httpx.Client() as client, respx.mock:
        mount(files, fail_first=2)
        assert cc.CrawlIndex(CRAWL, client).size() == len(files["cluster.idx"])
    with httpx.Client() as client, respx.mock:
        mount(files, fail_first=99)
        with pytest.raises(cc.CrawlIndexError):
            cc.CrawlIndex(CRAWL, client).size()


def test_harvest_is_resumable(tmp_path):
    files = fake_crawl(CDX_LINES)
    state_path = tmp_path / "state.json"
    lever = [p for p in cc.PATTERNS if p.ats == "lever"]
    with httpx.Client() as client, respx.mock:
        mount(files)
        state = cc.load_state(state_path)
        cc.harvest(cc.CrawlIndex(CRAWL, client), lever, state, state_path, max_blocks=1)
        first = list(state["tokens"]["lever"])
        state = cc.load_state(state_path)  # a new run picks up the saved state
        cc.harvest(cc.CrawlIndex(CRAWL, client), lever, state, state_path)
    assert first and set(first) <= set(state["tokens"]["lever"])
    expected = {cc.extract_token(lever[0], u) for u in _urls("co,lever,jobs)/")} - {""}
    assert {t.lower() for t in state["tokens"]["lever"]} == {t.lower() for t in expected}
    hits: list[str] = []
    with httpx.Client() as client, respx.mock:
        mount(files, hits)
        cc.harvest(cc.CrawlIndex(CRAWL, client), lever, cc.load_state(state_path), state_path)
    assert not any("cdx-" in h for h in hits)  # every block already read: nothing downloaded again


def _urls(prefix: str) -> list[str]:
    import json
    return [json.loads(ln.split(" ", 2)[2])["url"] for ln in CDX_LINES if ln.startswith(prefix)]


def test_check_verdicts_never_read_a_failure_as_an_empty_board():
    with httpx.Client() as client, respx.mock:
        respx.get(url__regex=r".*/postings/live\b.*").mock(return_value=httpx.Response(200, content=LEVER))
        respx.get(url__regex=r".*/postings/empty\b.*").mock(return_value=httpx.Response(200, json=[]))
        respx.get(url__regex=r".*/postings/gone\b.*").mock(return_value=httpx.Response(404))
        respx.get(url__regex=r".*/postings/busy\b.*").mock(return_value=httpx.Response(429))
        respx.get(url__regex=r".*/postings/slow\b.*").mock(side_effect=httpx.ReadTimeout("slow"))
        verdict, company = cc.check("lever", "live", client)
        assert verdict == "ok" and company.slug == "lever:live" and company.found_via == "commoncrawl"
        assert company.tier == 2 and company.last_job_count == 2 and company.country_hq == ""
        assert cc.check("lever", "empty", client) == ("empty", None)
        assert cc.check("lever", "gone", client) == ("gone", None)
        assert cc.check("lever", "busy", client) == ("retry", None)
        assert cc.check("lever", "slow", client) == ("retry", None)


def test_candidates_skip_registry_and_checked_tokens():
    state = {"tokens": {"lever": ["Malt", "swile", "new"], "ashby": ["x1"]}, "checked": {"lever:swile": "gone"},
             "blocks": {}}
    assert cc.candidates(state, {"lever:malt"}) == [("ashby", "x1"), ("lever", "new")]
    assert cc.candidates(state, set(), {"ashby"}) == [("ashby", "x1")]


def test_run_adds_only_verified_new_boards_and_resumes(tmp_path, capsys):
    reg = tmp_path / "companies.csv"
    existing = Company(slug="lever:keepme", name="Keep Me", ats="lever", board="keepme", tier=1,
                       found_via="manual", last_job_count=9)
    write_companies(reg, [existing])
    lines = [
        'co,lever,jobs)/keepme/1 20990101000000 {"url": "https://jobs.lever.co/keepme/1", "status": "200"}',
        'co,lever,jobs)/livebrd/1 20990101000000 {"url": "https://jobs.lever.co/livebrd/1", "status": "200"}',
        'co,lever,jobs)/livebrd/2 20990101000000 {"url": "https://jobs.lever.co/livebrd/2", "status": "200"}',
        'co,lever,jobs)/deadbrd 20990101000000 {"url": "https://jobs.lever.co/deadbrd", "status": "404"}',
        'co,lever,jobs)/busybrd 20990101000000 {"url": "https://jobs.lever.co/busybrd", "status": "200"}',
    ]
    files = fake_crawl(lines)
    state_path = tmp_path / "state.json"
    with httpx.Client() as client, respx.mock:
        mount(files)
        respx.get(url__regex=r"https://api\.lever\.co/v0/postings/livebrd.*").mock(
            return_value=httpx.Response(200, content=LEVER))
        respx.get(url__regex=r"https://api\.lever\.co/v0/postings/deadbrd.*").mock(return_value=httpx.Response(404))
        busy = respx.get(url__regex=r"https://api\.lever\.co/v0/postings/busybrd.*").mock(
            return_value=httpx.Response(503))
        keep = respx.get(url__regex=r"https://api\.lever\.co/v0/postings/keepme.*").mock(
            return_value=httpx.Response(200, content=LEVER))
        r = cc.run(reg, crawl_ids=[CRAWL], ats={"lever"}, state_path=state_path, client=client)
        assert not keep.called  # already in the registry: never re-verified here
        assert r["tokens"] == {"lever": 4} and r["candidates"] == 3
        assert r["verdicts"] == {"ok": 1, "empty": 0, "gone": 1, "retry": 1}
        assert r["added"] == {"lever": 1} and (r["registry_before"], r["registry_after"]) == (1, 2)
        rows = {c.slug: c for c in read_companies(reg)}
        assert rows["lever:keepme"] == existing
        assert rows["lever:livebrd"].found_via == "commoncrawl" and rows["lever:livebrd"].last_job_count == 2
        report = cc.format_report(r)
        assert "added lever: 1" in report and "registry 1 -> 2 boards" in report and "found_via commoncrawl: 1" in report

        # Second run: nothing re-downloaded, only the transient failure is retried.
        busy.calls.reset()
        r2 = cc.run(reg, crawl_ids=[CRAWL], ats={"lever"}, state_path=state_path, client=client)
        assert r2["candidates"] == 1 and busy.call_count >= 1 and r2["registry_after"] == 2


@pytest.mark.live
def test_live_commoncrawl_index_lists_ashby_tokens():
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        crawl = cc.latest_crawls(client, 1)[0]
        index = cc.CrawlIndex(crawl, client)
        p = cc.Pattern("ashby", "jobs.ashbyhq.com")
        tokens = {cc.extract_token(p, u) for b in index.blocks(p.surt) for u in index.urls(b, p.surt)} - {""}
    assert len(tokens) > 100


def test_breaker_stops_asking_a_throttling_host(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "BREAKER", 3)
    monkeypatch.setattr(cc, "WORKERS", 1)
    todo = [("lever", f"t{i}") for i in range(10)]
    state = {"tokens": {}, "checked": {}, "blocks": {}}
    with httpx.Client() as client, respx.mock:
        route = respx.get(url__regex=r"https://api\.lever\.co/.*").mock(return_value=httpx.Response(429))
        found, tally = cc.verify(todo, client, state, tmp_path / "s.json")
    assert route.call_count == 3 and tally["retry"] == 10 and not found and state["checked"] == {}


def _mount_failing(files: dict[str, bytes], bad, hits: list[str] | None = None):
    """Like `mount`, but a request for which `bad(name, range_start)` is true is always throttled (503)."""
    def handler(request: httpx.Request) -> httpx.Response:
        name = str(request.url).rsplit("/", 1)[1]
        m = re.match(r"bytes=(\d+)-(\d+)", request.headers.get("range", ""))
        if hits is not None:
            hits.append(f"{name}:{m.group(1) if m else ''}")
        if bad(name, int(m.group(1)) if m else None):
            return httpx.Response(503)
        body = files[name]
        if not m:
            return httpx.Response(200, content=body)
        a, b = int(m.group(1)), int(m.group(2))
        return httpx.Response(206, content=body[a:b + 1], headers={"content-range": f"bytes {a}-{b}/{len(body)}"})

    respx.route(url__startswith=BASE).mock(side_effect=handler)


def _lever_blocks(files: dict[str, bytes]) -> list[tuple[str, int, int]]:
    lever = next(p for p in cc.PATTERNS if p.ats == "lever")
    with httpx.Client() as client, respx.mock:
        mount(files)
        return cc.CrawlIndex(CRAWL, client).blocks(lever.surt)


def test_unreadable_block_is_skipped_recorded_and_retried_next_run(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "RETRIES", 2)
    files = fake_crawl(CDX_LINES, per_block=1)
    blocks = _lever_blocks(files)
    assert len(blocks) >= 3
    bad_offset = blocks[1][1]
    state_path = tmp_path / "state.json"
    lever = [p for p in cc.PATTERNS if p.ats == "lever"]
    with httpx.Client() as client, respx.mock:
        _mount_failing(files, lambda name, start: name.startswith("cdx-") and start == bad_offset)
        state = cc.load_state(state_path)
        out = cc.harvest(cc.CrawlIndex(CRAWL, client), lever, state, state_path)
    assert out == {"blocks_skipped": 1, "hosts_skipped": 0, "stopped": False}
    read = cc.load_state(state_path)["blocks"][f"{CRAWL}|{lever[0].host}"]
    assert f"cdx-00000.gz:{bad_offset}" not in read  # not marked read: retried next run
    assert len(read) == len(blocks) - 1  # every other block was read and saved

    hits: list[str] = []
    with httpx.Client() as client, respx.mock:
        _mount_failing(files, lambda name, start: False, hits)
        out2 = cc.harvest(cc.CrawlIndex(CRAWL, client), lever, cc.load_state(state_path), state_path)
    assert out2["blocks_skipped"] == 0
    assert [h for h in hits if h.startswith("cdx-")] == [f"cdx-00000.gz:{bad_offset}"]  # only the skipped block
    expected = {cc.extract_token(lever[0], u) for u in _urls("co,lever,jobs)/")} - {""}
    assert {t.lower() for t in cc.load_state(state_path)["tokens"]["lever"]} == {t.lower() for t in expected}


def test_index_breaker_stops_the_crawl_after_consecutive_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "RETRIES", 1)
    monkeypatch.setattr(cc, "INDEX_BREAKER", 3)
    files = fake_crawl(CDX_LINES, per_block=1)
    assert len(_lever_blocks(files)) > 3
    hits: list[str] = []
    with httpx.Client() as client, respx.mock:
        _mount_failing(files, lambda name, start: name.startswith("cdx-"), hits)
        out = cc.harvest(cc.CrawlIndex(CRAWL, client), list(cc.PATTERNS), cc.load_state(tmp_path / "s.json"),
                         tmp_path / "s.json")
    assert out["stopped"] and out["blocks_skipped"] == 3
    assert len([h for h in hits if h.startswith("cdx-")]) == 3  # no further block reads after the breaker


def test_unreadable_block_list_skips_the_host_and_run_reports_it(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "RETRIES", 1)
    reg = tmp_path / "companies.csv"
    write_companies(reg, [])
    files = fake_crawl(CDX_LINES)
    with httpx.Client() as client, respx.mock:
        _mount_failing(files, lambda name, start: name == "cluster.idx")
        r = cc.run(reg, crawl_ids=[CRAWL], ats={"lever"}, state_path=tmp_path / "s.json", client=client)
    assert r["skipped"] == {"blocks": 0, "hosts": 1, "crawls_stopped": 0}
    assert r["registry_after"] == 0
    assert "index unreadable: 0 blocks and 1 host lists skipped" in cc.format_report(r)


def test_corrupt_block_is_skipped_like_an_unreadable_one(tmp_path):
    files = fake_crawl(CDX_LINES, per_block=1)
    blocks = _lever_blocks(files)
    _, off, length = blocks[0]
    files["cdx-00000.gz"] = files["cdx-00000.gz"][:off] + b"x" * length + files["cdx-00000.gz"][off + length:]
    lever = [p for p in cc.PATTERNS if p.ats == "lever"]
    with httpx.Client() as client, respx.mock:
        mount(files)
        out = cc.harvest(cc.CrawlIndex(CRAWL, client), lever, cc.load_state(tmp_path / "s.json"), tmp_path / "s.json")
    assert out == {"blocks_skipped": 1, "hosts_skipped": 0, "stopped": False}
    assert len(cc.load_state(tmp_path / "s.json")["blocks"][f"{CRAWL}|{lever[0].host}"]) == len(blocks) - 1
