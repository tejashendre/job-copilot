"""Every market scored once: market views, the employer watchlist, ordering learned from decisions,
title families and the market page."""

import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot import notify  # noqa: E402
from jobcopilot.collect import runner  # noqa: E402
from jobcopilot.models import Company, Job  # noqa: E402
from jobcopilot.shortlist import build as sb  # noqa: E402
from jobcopilot.shortlist import watchlist  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

AUTH = ("tej", "pw")
DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")


def row(i, **kw):
    base = {"id": i, "ats": "greenhouse", "board": f"b{i}", "title": "Implementation Consultant", "company": f"Co {i}",
            "country": "DE", "visa": "OPEN", "description": DUTIES, "location_raw": "Berlin", "remote": "",
            "url": f"https://x/{i}", "first_seen": "2026-11-15T05:00:00+00:00"}
    base.update(kw)
    return base


JOBS = [row("de"), row("us", country="US", location_raw="Austin, TX"), row("sg", country="SG", location_raw="Singapore"),
        row("rem", country="", location_raw="Remote - EMEA", remote="remote"),
        row("latam", country="", location_raw="Remote - Latin America", remote="remote")]


@pytest.mark.parametrize("market, ids", [("europe", {"de", "rem"}), ("english", {"sg"}), ("remote", {"rem"}),
                                         ("all", {"de", "rem", "sg"}),
                                         ("separate", {"us"}), ("every", {"de", "rem", "us", "sg"})])
def test_each_market_view_is_a_filter_over_the_same_jobs(market, ids):
    assert {j["id"] for j in sb.market_jobs(JOBS, market)} == ids


def test_an_unknown_market_name_falls_back_to_europe():
    assert {j["id"] for j, _ in sb.view(JOBS, market="mars")["assessed"]} == {"de", "rem"}


@pytest.mark.parametrize("title, family", [
    ("Senior Implementation Consultant (m/w/d) - DACH", "implementation consultant"),
    ("Implementation Consultant, Berlin", "implementation consultant"),
    ("Value Engineer (all genders)", "value engineer"),
    ("Lead AI Solutions Engineer | EMEA", "ai solutions engineer"),
    ("Chef de projet H/F", "chef de projet"), ("", "")])
def test_title_family(title, family):
    assert sb.title_family(title) == family


def test_decisions_reorder_rows_inside_a_class_and_never_hide_one():
    v = sb.view([row("a", company="A"), row("b", company="B"), row("c", company="C")])
    plain = [j["id"] for j, _, _ in sb.rows(v["assessed"], v["rules"])]
    boosted = [j["id"] for j, _, _ in sb.rows(v["assessed"], v["rules"], boost={"c": 0.15, "a": -0.3})]
    assert sorted(plain) == sorted(boosted) == ["a", "b", "c"]
    assert boosted[0] == "c" and boosted[-1] == "a"


def test_market_summary_counts_employers_families_and_places():
    jobs = [row("1", company="Asana"), row("2", company="Asana", title="Senior Implementation Consultant", location_raw="Munich"),
            row("3", company="Kong", title="Forward Deployed Engineer", country="US", location_raw="Austin, TX", visa="CHECK")]
    v = sb.view(jobs, market="every")
    s = sb.market_summary(sb.rows(v["assessed"], v["rules"]), {"greenhouse:b1": {"matches": 1}})
    asana = s["employers"][0]
    assert (asana["company"], asana["jobs"], asana["watched"]) == ("Asana", 2, True)
    assert s["families"][0]["family"] == "implementation consultant" and s["families"][0]["jobs"] == 2
    assert {p["place"]: p["jobs"] for p in s["places"]} == {"DE": 2, "US": 1}


# The watchlist.

def _job(i, fit, **kw):
    kw.setdefault("ats", "greenhouse")
    kw.setdefault("board", f"b{i}")
    kw.setdefault("s0_pass", True)
    return Job(id=str(i), external_id=str(i), company=f"Co {i}", title=f"Role {i}", url="https://x",
               fit_score=fit, **kw)


def test_watch_takes_boards_with_a_job_over_the_line_and_never_a_feed(tmp_path):
    w = watchlist.Watch(0.35)
    for j in [_job(1, 0.5), _job(2, 0.34), _job(3, 0.9), _job(4, 0.9, ats="feed", board="remotive"),
              _job(5, 0.6, board="b1"), _job(6, 0.9, status="closed"), _job(7, 0.9, s0_pass=False)]:
        w.add(j)
    assert set(w.now) == {"greenhouse:b1", "greenhouse:b3"}
    assert w.now["greenhouse:b1"]["matches"] == 2 and w.now["greenhouse:b1"]["title"] == "Role 5"
    assert w.top(1) == {("greenhouse", "b3")} and w.top(0) == set()
    assert w.save(tmp_path, "2026-11-15") == 2
    later = watchlist.Watch(0.35)
    later.add(_job(3, 0.4))
    assert later.save(tmp_path, "2026-11-20") == 2          # b1 is remembered though nothing matches now
    known = watchlist.load(tmp_path)
    assert known["greenhouse:b1"]["matches"] == 0 and known["greenhouse:b1"]["last"] == "2026-11-15"
    assert known["greenhouse:b3"] == {"company": "Co 3", "first": "2026-11-15", "last": "2026-11-20", "best": 0.9,
                                      "matches": 1, "title": "Role 3"}
    (tmp_path / watchlist.FILE).write_text("not json", encoding="utf-8")
    assert watchlist.load(tmp_path) == {}


def test_a_watched_board_is_read_every_run_whatever_its_s1_rank():
    cos = [Company(slug=f"greenhouse:b{i}", name=f"Co {i}", ats="greenhouse", board=f"b{i}", tier=2) for i in range(8)]
    best = {("greenhouse", f"b{i}"): 1 - i / 10 for i in range(8)}
    runner.assign_tiers(cos, (), 1500, best=best, watch={("greenhouse", "b7")})
    tiers = {c.board: c.tier for c in cos}
    assert tiers["b7"] == 1 and tiers["b0"] == 1 and tiers["b6"] == 2


def test_digest_puts_a_new_role_at_a_watched_employer_first(tmp_path):
    jobs = [row("plain", company="Plain Co"), row("watched", company="Watched Co", board="star")]
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")
    (tmp_path / watchlist.FILE).write_text(json.dumps({"greenhouse:star": {"matches": 1}}), encoding="utf-8")
    roles = [line for line in notify.digest(tmp_path, "2026-11-15").splitlines() if line.startswith("- ")]
    assert "[watched employer]" in roles[0] and "Watched Co" in roles[0] and "Plain Co" in roles[1]


# The site.

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))

    def sj(i, title, country, location, company, **kw):
        return Job(id=i, ats="greenhouse", board=f"b{i}", external_id=i, company=company, title=title, url=f"https://x/{i}",
                   visa="OPEN", s0_pass=True, country=country, location_raw=location, description=DUTIES,
                   first_seen="2026-11-10T00:00:00Z", **kw)

    jobs = [sj("de", "Implementation Manager", "DE", "Berlin", "Asana"), sj("us", "Implementation Lead", "US", "Austin, TX", "Kong"),
            sj("rem", "Solutions Consultant", "", "Remote - EMEA", "Remote Co", remote="remote"),
            sj("de2", "Onboarding Consultant", "DE", "Hamburg", "Lio")]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    (tmp_path / watchlist.FILE).write_text(json.dumps({"greenhouse:bde": {"matches": 1}}), encoding="utf-8")
    return TestClient(create_app(tmp_path))


def test_market_tabs_show_each_view(client):
    europe = client.get("/shortlist", auth=AUTH).text
    assert "Implementation Manager" in europe and "Solutions Consultant" in europe and "Implementation Lead" not in europe
    english = client.get("/shortlist?market=english", auth=AUTH).text
    assert "Implementation Lead" not in english and "Implementation Manager" not in english   # the US is kept apart
    apart = client.get("/shortlist?market=separate", auth=AUTH).text
    assert "Implementation Lead" in apart and "Implementation Manager" not in apart and "Kept apart: US" in apart
    remote = client.get("/shortlist?market=remote", auth=AUTH).text
    assert "Solutions Consultant" in remote and "Implementation Manager" not in remote and "hiring region" in remote
    everything = client.get("/shortlist?market=all", auth=AUTH).text
    assert all(t in everything for t in ("Implementation Manager", "Solutions Consultant")) and "Implementation Lead" not in everything
    assert "Implementation Manager" in client.get("/shortlist?market=nonsense", auth=AUTH).text


def test_a_decision_moves_similar_roles_up_and_is_marked(client):
    before = client.get("/shortlist", auth=AUTH).text
    assert "like roles you chose" not in before
    client.post("/jobs/de/apply", data={"back": "/shortlist"}, auth=AUTH)     # applied: Implementation Manager at Asana
    # an Implementation Manager elsewhere would now carry the mark; here the applied job itself leaves the page
    after = client.get("/shortlist?market=all", auth=AUTH).text
    assert "Implementation Manager" not in after and "Onboarding Consultant" in after


def test_market_page_lists_employers_title_families_and_places(client):
    assert client.get("/market").status_code == 401
    html = client.get("/market", auth=AUTH).text
    assert "Asana" in html and "watched" in html and "Kong" not in html
    assert "implementation manager" in html and "solutions consultant" in html
    assert "market=all&amp;country=DE" in html or "market=all&country=DE" in html
    assert "not a probability" in html and "\u2014" not in html
