import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot.models import Job  # noqa: E402
from jobcopilot.site import store  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

AUTH = ("tej", "pw")


def job(i, visa, score, first_seen="2026-10-10T00:00:00Z", **kw):
    return Job(id=i, ats="greenhouse", board="b", external_id=i, company="Acme", title=f"Role {i}",
               url=f"https://x/{i}", visa=visa, s1_score=score, s0_pass=True, first_seen=first_seen, **kw)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    events = tmp_path / "events.jsonl"
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(events))
    jobs = [job("a", "CHECK", 0.9), job("b", "OPEN", 0.5), job("c", "OPEN", 0.7),
            job("d", "CLOSED", 0.99), job("e", "OPEN", 0.8, status="closed"),
            Job(id="f", ats="x", board="b", external_id="f", company="Z", title="Dropped", url="https://x/f",
                visa="OPEN", s1_score=1.0, s0_pass=False)]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    c = TestClient(create_app(tmp_path))
    c.events = events
    return c


def test_requires_auth(client):
    assert client.get("/").status_code == 401
    assert client.get("/", auth=("tej", "wrong")).status_code == 401


def test_locked_when_password_unset(client, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "")
    assert client.get("/", auth=("tej", "")).status_code == 401


def test_order_open_first_then_score_and_filters(client):
    body = client.get("/", auth=AUTH).text
    assert body.index("Role c") < body.index("Role b") < body.index("Role a")
    for hidden in ("Role d", "Role e", "Dropped"):
        assert hidden not in body


def test_new_since_last_visit(client):
    client.get("/", auth=AUTH)  # first visit logs a `shown` marker
    assert "Nothing new" in client.get("/", auth=AUTH).text
    assert "Role a" in client.get("/?all=1", auth=AUTH).text


def test_actions_append_events_and_hide_job(client):
    assert client.post("/jobs/a/save", auth=AUTH, follow_redirects=False).status_code == 303
    assert client.post("/jobs/b/apply", auth=AUTH).status_code == 200
    assert client.post("/jobs/c/skip", auth=AUTH, content="reason=wrong+country",
                       headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 200
    events = store.read_events(client.events)
    assert [(e["type"], e["job_id"]) for e in events] == [("saved", "a"), ("applied", "b"), ("skipped", "c")]
    assert events[2]["payload"] == {"reason": "wrong country", "title": "Role c", "company": "Acme"}
    assert events[0]["payload"] == {"title": "Role a", "company": "Acme"}   # the ranking learns from these
    assert "Nothing new" in client.get("/?all=1", auth=AUTH).text


def test_skip_needs_reason_and_unknown_job_404(client):
    assert client.post("/jobs/a/skip", auth=AUTH).status_code == 422
    assert client.post("/jobs/zzz/save", auth=AUTH).status_code == 404
    assert client.post("/jobs/a/delete", auth=AUTH).status_code == 404
    assert not client.events.exists()


def _write(tmp_path, jobs):
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")


def test_same_title_across_cities_is_one_row(client, tmp_path):
    jobs = [job(f"m{i}", "OPEN", 0.9 - i / 100, location_raw=city, country="DE", description="Build things")
            for i, city in enumerate(["Berlin", "Munich", "Hamburg"])]
    for j in jobs:
        j.title = "Account Executive"
    _write(tmp_path, jobs)
    body = client.get("/", auth=AUTH).text
    assert body.count("Account Executive") == 1
    assert "3 locations" in body and "Munich" in body and "Hamburg" in body


def test_deciding_one_city_hides_the_group(client, tmp_path):
    jobs = [job("p1", "OPEN", 0.9, location_raw="Berlin"), job("p2", "OPEN", 0.8, location_raw="Paris")]
    for j in jobs:
        j.title = "Same Role"
    _write(tmp_path, jobs)
    client.post("/jobs/p1/save", auth=AUTH)
    assert "Nothing new" in client.get("/?all=1", auth=AUTH).text


def test_filters(client, tmp_path):
    _write(tmp_path, [job("a", "OPEN", 0.9, country="DE", remote="remote"), job("b", "CHECK", 0.8, country="FR"),
                      job("c", "", 0.7, country="DE", remote="onsite")])
    get = lambda q: client.get("/?all=1&" + q, auth=AUTH).text  # noqa: E731
    assert "Role a" in get("country=DE") and "Role b" not in get("country=DE")
    assert "Role b" in get("visa=CHECK") and "Role a" not in get("visa=CHECK")
    assert "Role c" in get("visa=unknown") and "Role a" not in get("visa=unknown")
    assert "Role a" in get("remote=remote") and "Role c" not in get("remote=remote")


def test_pages_of_50_and_paging_keeps_marker(client, tmp_path):
    _write(tmp_path, [job(f"j{i:03d}", "OPEN", 1 - i / 1000) for i in range(120)])
    p1 = client.get("/", auth=AUTH).text
    assert p1.count('class="job"') == 50 and "Page 1 of 3" in p1 and "page=2" in p1
    n_events = len(store.read_events(client.events))
    p3 = client.get("/?all=1&page=3", auth=AUTH).text
    assert p3.count('class="job"') == 20
    assert len(store.read_events(client.events)) == n_events


def test_row_expands_with_description_and_visa_reason(client, tmp_path):
    _write(tmp_path, [job("a", "OPEN", 0.9, description="Full text here", visa_reason="employer sponsors")])
    body = client.get("/", auth=AUTH).text
    assert "<details>" in body and "Full text here" in body and "employer sponsors" in body
    assert 'name="viewport"' in body


def test_3000_job_page_is_small_and_fast(client, tmp_path):
    import time
    _write(tmp_path, [job(f"j{i:04d}", "OPEN", 1 - i / 5000, description="word " * 300, location_raw="Berlin",
                          country="DE", visa_reason="reason " * 20) for i in range(3000)])
    start = time.perf_counter()
    r = client.get("/", auth=AUTH)
    elapsed = time.perf_counter() - start
    print(f"3000-job page: {len(r.content)} bytes, {elapsed:.2f}s")
    assert len(r.content) < 500_000 and elapsed < 2


def test_label_is_saved_shown_and_latest_wins(client, tmp_path, monkeypatch):
    labels = tmp_path / "labels.csv"
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(labels))
    jid = client.get("/?all=1", auth=AUTH).text.split('id="job-', 1)[1].split('"', 1)[0]
    r = client.post(f"/jobs/{jid}/label", data={"label": "maybe", "reason": "good company, heavy targets",
                                                 "back": "/?all=1&page=1"}, auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/?all=1&page=1#job-{jid}"
    client.post(f"/jobs/{jid}/label", data={"label": "apply", "reason": "customer onboarding, my lane"}, auth=AUTH)
    from jobcopilot.site import store
    got = store.read_labels(labels)
    assert got[jid]["label"] == "apply" and got[jid]["reason"] == "customer onboarding, my lane"
    page = client.get("/?all=1", auth=AUTH).text
    assert "labelled: apply" in page and "Labelled: 1 of 30" in page


def test_label_needs_a_reason_a_valid_choice_and_a_local_redirect(client, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    jid = client.get("/?all=1", auth=AUTH).text.split('id="job-', 1)[1].split('"', 1)[0]
    assert client.post(f"/jobs/{jid}/label", data={"label": "apply", "reason": " "}, auth=AUTH).status_code == 422
    assert client.post(f"/jobs/{jid}/label", data={"label": "yes", "reason": "x"}, auth=AUTH).status_code == 422
    assert client.post("/jobs/nope/label", data={"label": "no", "reason": "x"}, auth=AUTH).status_code == 404
    r = client.post(f"/jobs/{jid}/label", data={"label": "no", "reason": "x", "back": "https://evil.example/"},
                    auth=AUTH, follow_redirects=False)
    assert r.headers["location"].startswith("/?all=1")


def test_old_three_column_label_file_is_upgraded(tmp_path):
    from jobcopilot.models import Job
    from jobcopilot.site import store
    path = tmp_path / "eval_labels.csv"
    path.write_text("job_url,label,reason\n# label: apply | maybe | no.\n", encoding="utf-8")
    j = Job(id="j1", ats="ashby", board="x", external_id="1", company="X", title="T", url="https://x/1")
    store.append_label(path, j, "no", "pure cold calling")
    assert path.read_text(encoding="utf-8").splitlines()[0] == ",".join(store.LABEL_COLUMNS)
    assert store.read_labels(path)["j1"]["label"] == "no"


def test_local_no_login_mode_serves_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    (tmp_path / "jobs_live.jsonl").write_text(json.dumps(job("a", "OPEN", 0.5).to_dict()), encoding="utf-8")
    assert TestClient(create_app(tmp_path, require_login=False)).get("/?all=1").status_code == 200
    assert TestClient(create_app(tmp_path)).get("/?all=1").status_code == 401   # default still locked


def test_no_login_is_refused_for_a_non_loopback_host():
    from jobcopilot import cli
    assert cli.main(["serve", "--local-no-login", "--host", "0.0.0.0"]) == 1


def test_label_mode_saves_reason_tags_and_moves_to_the_next_job(client, tmp_path, monkeypatch):
    labels = tmp_path / "labels.csv"
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(labels))
    page = client.get("/label", auth=AUTH).text
    first = page.split('action="/label/', 1)[1].split('"', 1)[0]
    assert "Needs a language" in page and "Labelled 0 of 30" in page
    r = client.post(f"/label/{first}", data={"label": "no", "tag": ["language", "too_senior"], "note": ""},
                    auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/label"
    from jobcopilot.site import store
    row = store.read_labels(labels)[first]
    assert row["label"] == "no" and row["tags"] == "language,too_senior"
    assert row["reason"].startswith("Needs a language")
    second = client.get("/label", auth=AUTH).text.split('action="/label/', 1)[1].split('"', 1)[0]
    assert second != first


def test_label_mode_needs_a_reason_and_skip_moves_on(client, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    page = client.get("/label", auth=AUTH).text
    first = page.split('action="/label/', 1)[1].split('"', 1)[0]
    assert client.post(f"/label/{first}", data={"label": "apply"}, auth=AUTH).status_code == 422
    nxt = client.get(f"/label?skip={first}", auth=AUTH).text.split('action="/label/', 1)[1].split('"', 1)[0]
    assert nxt != first


def test_label_queue_shows_one_job_per_company_title_and_rotates_buckets():
    from jobcopilot.models import Job
    from jobcopilot.site import labelling

    def j(i, title, visa="CHECK", score=0.5, country=""):
        return Job(id=i, ats="greenhouse", board="b", external_id=i, company="Acme", title=title,
                   url=f"https://x/{i}", visa=visa, s1_score=score, s0_pass=True, country=country)
    jobs = [j("1", "Ops Lead", score=0.9), j("2", "Ops Lead", score=0.8),   # same role, two cities
            j("3", "Onboarding", visa="OPEN", score=0.2), j("4", "Analyst", country="FR", score=0.1)]
    pool = labelling.candidates(jobs, {}, set())
    assert [x.id for x in pool].count("2") == 0          # duplicate title collapsed
    picks = [labelling.next_job(jobs, {str(k): {"label": "no"} for k in range(n)}, set())[1] for n in range(4)]
    assert set(picks) >= {"top", "open", "priority"}


def test_healthz_needs_no_login_and_returns_no_data(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "u")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "p")
    c = TestClient(create_app(tmp_path))
    assert c.get("/").status_code == 401
    r = c.get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_login_page_sets_session_cookie_and_no_browser_popup(client):
    r = client.get("/", headers={"accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")
    assert "www-authenticate" not in client.get("/").headers          # no native popup, ever
    assert client.get("/login").status_code == 200
    bad = client.post("/login", data={"username": "tej", "password": "no", "next": "/"}, follow_redirects=False)
    assert bad.status_code == 303 and "error=1" in bad.headers["location"] and "set-cookie" not in bad.headers
    ok = client.post("/login", data={"username": "tej", "password": "pw", "next": "/?all=1"}, follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/?all=1"
    assert "httponly" in ok.headers["set-cookie"].lower()
    assert client.get("/?all=1").status_code == 200                    # cookie jar carries the session
    assert client.post("/jobs/a/save", follow_redirects=False).status_code == 303


def test_forged_or_stale_cookie_and_open_redirect_rejected(client, monkeypatch):
    client.cookies.set("jc_session", "Zm9vfDk5OTk5OTk5OTk=.deadbeef")
    assert client.get("/").status_code == 401
    ok = client.post("/login", data={"username": "tej", "password": "pw", "next": "//evil.com"}, follow_redirects=False)
    assert ok.headers["location"] == "/"
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "changed")          # new password invalidates old sessions
    assert client.get("/").status_code == 401


def test_skip_with_a_reason_chip_records_the_tag(client):
    body = client.get("/", auth=AUTH).text
    assert '<option value="not_my_field">Not my field</option>' in body
    assert client.post("/jobs/a/skip", auth=AUTH, content="tag=not_my_field&tag=bogus&reason=",
                       headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 200
    (event,) = [e for e in store.read_events(client.events) if e["type"] == "skipped"]
    assert event["payload"] == {"title": "Role a", "company": "Acme", "reason": "Not my field", "tags": ["not_my_field"]}


def test_a_job_labelled_no_leaves_the_new_view_but_stays_under_all(client, tmp_path, monkeypatch):
    labels = tmp_path / "labels.csv"
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(labels))
    jobs = {j.id: j for j in store.load_jobs(tmp_path)}
    store.append_label(labels, jobs["a"], "no", "Not my field", ["not_my_field"])
    store.append_label(labels, jobs["b"], "maybe", "Good stretch", ["good_stretch"])
    new = client.get("/", auth=AUTH).text
    assert "Role a" not in new and "Role b" in new and "Role c" in new
    assert "Role a" in client.get("/?all=1", auth=AUTH).text


def test_today_shows_the_ai_triage_and_the_dossier_draft(client, tmp_path):
    (tmp_path / "s2.jsonl").write_text(json.dumps({"id": "c", "verdict": "maybe", "requirements": [
        {"text": "SQL <b>", "kind": "soft", "status": "BRIDGEABLE"}]}) + "\n", encoding="utf-8")
    (tmp_path / "dossiers.jsonl").write_text(json.dumps({
        "id": "c", "note": "Draft.", "pitches": ["Pitch one", "Pitch two", "Pitch three"], "question": "How?",
        "fit": [{"requirement": "SQL", "status": "BRIDGEABLE", "evidence": "30/60/90 plan", "talking_point": "I learn fast"}],
        "reach": [{"who": "Hiring manager", "where": "Team page", "angle": "The backlog"}],
        "proof_of_work": "A checklist", "follow_up_days": [5, 12]}) + "\n", encoding="utf-8")
    body = client.get("/", auth=AUTH).text
    assert "AI: maybe" in body and "BRIDGEABLE (soft): SQL &lt;b&gt;" in body          # escaped, never raw HTML
    assert "Pitch three" in body and "follow up on day 5 and day 12, then stop" in body and "Hiring manager" in body


DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")


@pytest.fixture
def shortlist_client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    from jobcopilot import config as _config
    monkeypatch.setattr(_config, "eligibility_apply_when_silent", lambda: False)   # these tests read the strict rule

    def sj(i, visa, title, country, description=DUTIES):
        return Job(id=i, ats="greenhouse", board="b", external_id=i, company=f"Co {i}", title=title,
                   url=f"https://x/{i}", visa=visa, s1_score=0.5, s0_pass=True, country=country,
                   description=description, first_seen="2026-11-10T00:00:00Z")

    jobs = [sj("open", "OPEN", "Implementation Manager", "DE"), sj("check", "CHECK", "Implementation Consultant", "FR"),
            sj("us", "OPEN", "Implementation Lead", "US"),
            sj("off", "OPEN", "Accountant", "DE", "Bookkeeping and tax filings.")]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    return TestClient(create_app(tmp_path))


def test_shortlist_needs_login(shortlist_client):
    assert shortlist_client.get("/shortlist").status_code == 401


def test_manual_boards_and_guide(shortlist_client, tmp_path):
    for path in ("/workday", "/guide", "/guide.txt"):
        assert shortlist_client.get(path).status_code == 401
    html = shortlist_client.get("/workday", auth=AUTH).text
    assert html.count(".myworkdayjobs.com/") == 278
    assert "https://3m.wd1.myworkdayjobs.com/Search" in html
    assert "/wday/cxs/" not in html
    assert "/apply-queue/apply_queue.md" in shortlist_client.get("/guide", auth=AUTH).text
    assert "I applied" in shortlist_client.get("/guide.txt", auth=AUTH).text
    assert "3m.wd1" in shortlist_client.get("/workday?q=3m", auth=AUTH).text
    (tmp_path / "run_health.json").write_text(json.dumps({"boards_failed": [
        "workday:3m.wd1/search: HTTP 429 from https://example.org"]}))
    html = shortlist_client.get("/workday?view=latest", auth=AUTH).text
    assert "Rate limited" in html and html.count(".myworkdayjobs.com/") == 1


def test_daily_goal_counts_confirmed_applications_on_the_india_calendar(shortlist_client, monkeypatch):
    from jobcopilot.site import store

    monkeypatch.setattr(store, "now_iso", lambda: "2026-12-07T18:29:59Z")
    shortlist_client.post("/jobs/open/apply", auth=AUTH)
    monkeypatch.setattr(store, "now_iso", lambda: "2026-12-07T18:30:00Z")
    shortlist_client.post("/jobs/open/apply", auth=AUTH)  # a retry cannot earn a second day
    shortlist_client.post("/jobs/check/save", auth=AUTH)
    body = shortlist_client.get("/shortlist", auth=AUTH).text
    assert "0 of 1 applications today" in body
    assert "1 of the last 7 days" in body
    shortlist_client.post("/jobs/check/apply", auth=AUTH)
    shortlist_client.post("/jobs/check/apply", auth=AUTH)
    body = shortlist_client.get("/applied", auth=AUTH).text
    assert "1 of 1 applications today" in body
    assert "2 of the last 7 days" in body


def test_shortlist_shows_europe_matches_with_class_and_employer_link(shortlist_client):
    html = shortlist_client.get("/shortlist", auth=AUTH).text
    assert "Implementation Manager" in html and "Implementation Consultant" in html
    assert "Implementation Lead" not in html and "Accountant" not in html   # not Europe; not the desired work
    assert "APPLY NOW" in html and "REVIEW / CLARIFY" in html
    assert 'href="https://x/open"' in html
    assert "not a probability" in html and "\u2014" not in html
    only_apply = shortlist_client.get("/shortlist?show=apply", auth=AUTH).text
    assert "Implementation Manager" in only_apply and "Implementation Consultant" not in only_apply
    assert "Implementation Manager" not in shortlist_client.get("/shortlist?country=FR", auth=AUTH).text


def test_marking_applied_removes_the_job_and_returns_to_the_shortlist(shortlist_client):
    r = shortlist_client.post("/jobs/open/apply", data={"back": "/shortlist"}, auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/shortlist"
    assert "Implementation Manager" not in shortlist_client.get("/shortlist", auth=AUTH).text
    r = shortlist_client.post("/jobs/check/save", data={"back": "//evil.example"}, auth=AUTH, follow_redirects=False)
    assert r.headers["location"] == "/?all=1"                                # never redirects off the site
    assert "Implementation Consultant" in shortlist_client.get("/shortlist", auth=AUTH).text   # saved jobs stay


def test_applied_page_lists_applications_with_the_next_follow_up(shortlist_client):
    assert shortlist_client.get("/applied").status_code == 401
    assert "No application recorded yet" in shortlist_client.get("/applied", auth=AUTH).text
    shortlist_client.post("/jobs/open/apply", data={"back": "/shortlist"}, auth=AUTH)
    html = shortlist_client.get("/applied", auth=AUTH).text
    assert "Implementation Manager" in html and "Co open" in html
    assert "follow up on day 5 (in 5 days)" in html and 'href="https://x/open"' in html
    shortlist_client.post("/jobs/open/skip", data={"reason": "changed my mind"}, auth=AUTH)   # a later decision wins
    assert "Implementation Manager" not in shortlist_client.get("/applied", auth=AUTH).text


def test_shortlist_shows_the_dossier_and_ai_triage_when_they_exist(shortlist_client, tmp_path):
    (tmp_path / "dossiers.jsonl").write_text(json.dumps({"id": "open", "note": "Draft note", "pitches": ["Pitch one"],
        "question": "Q?", "fit": [{"status": "PROVEN", "requirement": "Onboarding", "evidence": "Northwind"}]}) + "\n", encoding="utf-8")
    (tmp_path / "s2.jsonl").write_text(json.dumps({"id": "open", "verdict": "apply",
        "requirements": [{"status": "PROVEN", "kind": "soft", "text": "3 years"}]}) + "\n", encoding="utf-8")
    html = shortlist_client.get("/shortlist", auth=AUTH).text
    assert "Dossier draft" in html and "Pitch one" in html and "AI triage: apply" in html
    assert "last confirmed open" not in html or "2026" in html


def test_all_jobs_is_never_blank_and_sorts_jobs_by_kind_of_relevance(client):
    cold = client.get("/?all=1", auth=AUTH).text     # a cold start never waits for the assessment
    assert "Role a" in cold
    client.app.state.warm_once()                     # what the background thread does on the server
    client.get("/", auth=AUTH)                       # the first visit moves the "new since" marker
    again = client.get("/", auth=AUTH).text          # nothing is new now: the page used to be empty
    assert "Nothing new since your last visit" in again and "Role a" in again and "every undecided job" in again
    assert "Everything (" in again and "Apply now (" in again and "Outside your markets (" in again
    assert "All jobs</a>" in again and "All new jobs" not in again
    none = client.get("/?all=1&fit=apply", auth=AUTH).text   # the fixture jobs match none of the desired work
    assert "No job matches these filters" in none and "Role a" not in none
    assert "Role a" in client.get("/?all=1&fit=nonsense", auth=AUTH).text   # an unknown kind is ignored


def test_pages_are_compressed_and_files_are_parsed_once_until_they_change(client, monkeypatch):
    r = client.get("/?all=1", auth=AUTH, headers={"accept-encoding": "gzip"})
    assert r.headers.get("content-encoding") == "gzip" and "Role a" in r.text
    calls = []
    real = store._parse_jobs
    monkeypatch.setattr(store, "_parse_jobs", lambda path: calls.append(path) or real(path))
    for _ in range(3):
        client.get("/?all=1", auth=AUTH)
    assert calls == []                               # served from memory: the file did not change
    client.post("/jobs/a/save", auth=AUTH)           # a decision changes events.jsonl, and is seen at once
    assert "Role a" not in client.get("/?all=1", auth=AUTH).text


def test_apply_queue_download_needs_login_and_serves_the_queue(client):
    assert client.get("/apply-queue/apply_queue.md").status_code == 401
    r = client.get("/apply-queue/apply_queue.md", auth=AUTH)
    assert r.status_code == 200 and r.text.startswith("# Apply queue")
    assert "attachment" in r.headers["content-disposition"]
    assert client.get("/apply-queue/abroad_secret.md", auth=AUTH).status_code == 404


def test_apply_queue_serves_one_file_per_listed_job(shortlist_client):
    client = shortlist_client
    assert client.get("/apply-queue/apply_today.md", auth=AUTH).text.startswith("# Apply today")
    main = client.get("/apply-queue/apply_queue.md", auth=AUTH).text
    ids = [line.split("`")[1] for line in main.splitlines() if line.startswith("- Job id: `")]
    assert ids, "the fixture queue lists no job"
    r = client.get(f"/apply-queue/jd/{ids[0]}.md", auth=AUTH)
    assert r.status_code == 200 and "## Full job description" in r.text
    assert r.headers["content-disposition"].endswith(f'filename="{ids[0]}.md"')
    assert client.get(f"/apply-queue/jd/{ids[0]}.md").status_code == 401
    assert client.get("/apply-queue/jd/unknown.md", auth=AUTH).status_code == 404
    assert client.get("/apply-queue/jd/../etc/passwd", auth=AUTH).status_code == 404
