"""Slice Q.3: full posting texts for the apply queue's per-job files (shortlist/fulltext.py)."""

import json
from pathlib import Path

import httpx

from jobcopilot import config
from jobcopilot.collect.common import BoardError
from jobcopilot.shortlist import fulltext, queue

FIX = Path(__file__).parent / "fixtures" / "fulltext"


def _fix(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _client():
    """Answers each public board URL from a saved fixture; anything else is a 404."""
    routes = {
        "boards-api.greenhouse.io/v1/boards/acme/jobs/4001": _fix("greenhouse_job.json"),
        "api.lever.co/v0/postings/lev/lv-1": _fix("lever_posting.json"),
        "api.ashbyhq.com/posting-api/job-board/ash": _fix("ashby_board.json"),
        "rec.recruitee.com/api/offers/": _fix("recruitee_board.json"),
    }
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.url.host + request.url.path
        seen.append(key)
        return httpx.Response(200, json=routes[key]) if key in routes else httpx.Response(404, json={})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_each_board_gives_the_whole_posting_from_its_fixture():
    client, seen = _client()
    r = fulltext.Reader(client)
    gh = r.text({"ats": "greenhouse", "board": "acme", "external_id": "4001"})
    assert len(gh) > 2000 and "Stakeholder management" in gh and "<" not in gh   # unescaped HTML, then text
    lv = r.text({"ats": "lever", "board": "lev", "external_id": "lv-1"})
    assert lv.index("discovery workshops") < lv.index("What you will do") < lv.index("Scope pilots")
    assert "Requirements" in lv and lv.endswith("We sponsor visas where the law allows.")
    assert r.text({"ats": "ashby", "board": "ash", "external_id": "ab-1"}).startswith("Own the rollout plan.")
    assert r.text({"ats": "ashby", "board": "ash", "external_id": "ab-2"}) == "Build the reporting."
    assert seen.count("api.ashbyhq.com/posting-api/job-board/ash") == 1              # a board is read once per run
    rc = r.text({"ats": "recruitee", "board": "rec", "external_id": "77"})
    assert "Lead the change programme." in rc and "Workshop facilitation" in rc
    assert r.text({"ats": "teamtailor", "board": "tt", "external_id": "1"}) == ""     # not supported: no request
    for gone in ({"ats": "ashby", "board": "ash", "external_id": "gone"},          # board read, job not on it
                 {"ats": "greenhouse", "board": "acme", "external_id": "closed"}):   # the board answers 404
        try:
            r.text(gone)
            raise AssertionError("a job the board no longer has must raise Closed")
        except fulltext.Closed:
            pass


def test_texts_are_capped():
    assert len(fulltext.ashby_texts({"jobs": [{"id": "x", "descriptionPlain": "a" * 50000}]})["x"]) == fulltext.TEXT_LIMIT


def test_fill_reads_once_remembers_failures_for_the_day_and_keeps_only_listed_jobs(tmp_path):
    path = tmp_path / "job_texts.jsonl"
    calls = []

    def fetch(j):
        calls.append(j["id"])
        if j["id"] == "bad":
            raise BoardError("404")
        return f"full text of {j['id']}"

    jobs = [{"id": "a", "ats": "greenhouse"}, {"id": "bad", "ats": "lever"}, {"id": "tt", "ats": "teamtailor"}]
    path.write_text(json.dumps({"id": "old", "text": "gone job", "read": "2026-12-01"}) + "\n", encoding="utf-8")
    res = fulltext.fill(jobs, path, today="2026-12-09", fetch=fetch)
    assert (res["read"], res["failed"], res["unsupported"]) == (1, 1, 1) and res["texts"]["a"] == "full text of a"
    rows = {r["id"]: r for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())}
    assert set(rows) == {"a", "bad"} and rows["bad"] == {"id": "bad", "text": "", "failed": "2026-12-09"}
    calls.clear()
    res = fulltext.fill(jobs, path, today="2026-12-09", fetch=fetch)
    assert calls == [] and res["cached"] == 1 and res["failed"] == 1                 # nothing read again today
    fulltext.fill(jobs, path, today="2026-12-10", fetch=fetch)
    assert calls == ["bad"]                                                             # a failure is retried next day


def test_fill_stops_on_budget_and_after_failures_in_a_row(tmp_path):
    jobs = [{"id": str(n), "ats": "greenhouse"} for n in range(10)]

    def broken(j):
        raise httpx.ConnectError("down")

    res = fulltext.fill(jobs, tmp_path / "t.jsonl", today="d", fetch=broken)
    assert res["failed"] == fulltext.STOP_AFTER and res["left"] == 10 - fulltext.STOP_AFTER
    ticks = iter(range(100))
    res = fulltext.fill(jobs, tmp_path / "u.jsonl", today="d", fetch=lambda j: "x", budget=2.5,
                        clock=lambda: next(ticks))
    assert res["read"] == 2 and res["left"] == 8                                       # ticks 1 and 2 fit in 2.5 s


CUSTOMER = ("You will run customer discovery with business stakeholders, map their processes, scope AI "
            "prototypes and demos, integrate them with APIs, drive adoption and measure the business value (ROI).")


def _queue_setup(tmp_path, monkeypatch, jobs):
    monkeypatch.setattr(config, "eligibility_apply_when_silent", lambda: False)
    monkeypatch.setattr(queue, "separate_markets", lambda: [])
    monkeypatch.setattr(queue, "description_url", lambda: "https://example.test/jd/{id}.md")
    monkeypatch.setattr(config, "eligibility_status", lambda: {"DE": "needs_sponsorship", "IN": "confirmed_right_to_work"})
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")


def _job(jid, **kw):
    cut = (CUSTOMER + " ") * 20
    base = {"id": jid, "title": "Implementation Consultant", "company": "Acme " + jid, "country": "DE", "visa": "OPEN",
            "description": cut[:1500], "ats": "greenhouse", "board": "acme", "external_id": jid,
            "location_raw": "Berlin", "url": f"https://example.test/{jid}", "first_seen": "2026-12-01T00:00:00+00:00",
            "languages_required": [], "knockout_question": "", "years_asked": None}
    base.update(kw)
    return base


def test_queue_writes_one_file_per_job_with_the_whole_posting(tmp_path, monkeypatch):
    _queue_setup(tmp_path, monkeypatch, [_job("a"), _job("b", ats="teamtailor")])
    (tmp_path / "jd").mkdir()
    (tmp_path / "jd" / "stale.md").write_text("old", encoding="utf-8")
    full = CUSTOMER + " " + "Requirements: German is a plus. " * 200
    q = queue.write(tmp_path, today="2026-12-09", fetch_texts=True, fetch=lambda j: full)
    files = sorted(p.name for p in (tmp_path / "jd").iterdir())
    assert files == ["a.md", "b.md"]                                  # the stale file of a job no longer listed is gone
    a = (tmp_path / "jd" / "a.md").read_text(encoding="utf-8")
    assert a.startswith("# ") and "## Full job description" in a and full.strip()[:-1] in a and len(a) > 6000
    assert "- Right-to-work answer:" in a and "Never submit an application" in a and "Cut:" not in a
    b = (tmp_path / "jd" / "b.md").read_text(encoding="utf-8")
    assert "Cut: only the start of this posting" in b                 # a board not supported keeps the cut copy
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert "- Full job description: `data/jd/a.md` on the data branch: https://example.test/jd/a.md" in main
    assert q["jd_files"] == 2 and q["jd_cut"] == 1 and q["texts"]["read"] == 1 and q["texts"]["unsupported"] == 1
    assert "German is a plus" not in (tmp_path / queue.JSON_NAME).read_text(encoding="utf-8")   # texts live in the job files
    assert "\u2014" not in a + b + main
    calls = []
    queue.write(tmp_path, today="2026-12-09", fetch_texts=True, fetch=lambda j: calls.append(j) or full)
    assert calls == []                                                 # read once, then from data/job_texts.jsonl
    assert full.strip()[:-1] in (tmp_path / "jd" / "a.md").read_text(encoding="utf-8")


def test_queue_without_fetching_uses_saved_texts_only(tmp_path, monkeypatch):
    _queue_setup(tmp_path, monkeypatch, [_job("a")])
    (tmp_path / queue.TEXTS_NAME).write_text(json.dumps({"id": "a", "text": "SAVED FULL TEXT", "read": "d"}) + "\n",
                                             encoding="utf-8")
    queue.write(tmp_path, today="2026-12-09")
    assert "SAVED FULL TEXT" in (tmp_path / "jd" / "a.md").read_text(encoding="utf-8")


def test_a_job_its_board_reports_closed_leaves_the_queue(tmp_path, monkeypatch):
    _queue_setup(tmp_path, monkeypatch, [_job("live"), _job("gone"), _job("down")])

    def fetch(j):
        if j["id"] == "gone":
            raise fulltext.Closed("HTTP 404 from board")
        if j["id"] == "down":
            raise BoardError("HTTP 503 from board", retryable=True)   # a failure, not a closing
        return "full text " * 300

    q = queue.write(tmp_path, today="2026-12-09", fetch_texts=True, fetch=fetch)
    listed = {i["id"] for i in q["abroad"]}
    assert listed == {"live", "down"} and q["closed"] == 1 and not (tmp_path / "jd" / "gone.md").exists()
    assert "closed on the employer's own board: 1" in (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert "full text" in (tmp_path / "jd" / "live.md").read_text(encoding="utf-8")   # texts kept after the rebuild
    calls = []
    q = queue.write(tmp_path, today="2026-12-10", fetch_texts=True, fetch=lambda j: calls.append(j["id"]) or "x")
    assert "gone" not in calls and "gone" not in {i["id"] for i in q["abroad"]}       # closed is remembered
    q = queue.write(tmp_path, today="2026-12-10")                                      # the site path, no fetching
    assert "gone" not in {i["id"] for i in q["abroad"]}
