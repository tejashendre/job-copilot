import json

from jobcopilot import config
from jobcopilot.shortlist import queue

CUSTOMER = ("You will run customer discovery with business stakeholders, map their processes, scope AI "
            "prototypes and demos, integrate them with APIs, drive adoption and measure the business value (ROI).")


def job(**kw):
    base = {"id": "j1", "title": "Implementation Consultant", "company": "Acme", "country": "DE", "visa": "CHECK",
            "description": CUSTOMER + " \u2014 a dash.", "knockout_question": "", "years_asked": None,
            "languages_required": [], "location_raw": "Berlin", "url": "https://example.com/j1",
            "first_seen": "2026-11-10T00:00:00+00:00"}
    base.update(kw)
    return base


def _setup(tmp_path, monkeypatch, jobs, apart=()):
    monkeypatch.setattr(config, "eligibility_apply_when_silent", lambda: False)   # strict rule unless a test says so
    monkeypatch.setattr(queue, "separate_markets", lambda: list(apart))
    monkeypatch.setattr(config, "eligibility_status", lambda: {"DE": "needs_sponsorship", "IN": "confirmed_right_to_work"})
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")


def test_every_fit_abroad_is_listed_india_apart_and_classes_unchanged(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [
        job(id="in", company="A", country="IN", location_raw="Pune, India"),
        job(id="open", company="B", visa="OPEN"),
        job(id="check", company="C"),
    ])
    q = queue.write(tmp_path, today="2026-12-08")
    abroad = {i["id"]: i for i in q["abroad"]}
    assert set(abroad) == {"open", "check"} and [i["id"] for i in q["india"]] == ["in"]
    assert abroad["check"]["tier"] == queue.TIER_SPONSOR
    assert abroad["check"]["class"] == "REVIEW / CLARIFY"     # listed, never promoted to APPLY NOW
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert "sponsorship to ask" in main and main.index("Outside India") < main.index("India: APPLY NOW")
    files = [queue.QUEUE_NAME, queue.ABROAD_NAME, queue.REVIEW_NAME, queue.JSON_NAME]
    assert "\u2014" not in "".join((tmp_path / f).read_text(encoding="utf-8") for f in files)
    assert "Never submit an application" in main


def test_abroad_order_is_level_then_fit_and_top_limits_section_one(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [
        job(id="senior", company="S", title="Senior Implementation Consultant", visa="OPEN"),
        job(id="junior", company="J", title="Junior Implementation Consultant"),
        job(id="weak", company="W", title="Junior Implementation Consultant", description=CUSTOMER[:120]),
    ])
    q = queue.write(tmp_path, top=1)
    order = [i["id"] for i in q["abroad"]]
    assert order.index("junior") < order.index("senior")
    assert order[0] == "junior"
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert main.count("- Job id:") == 1                 # top=1 in section 1; no India jobs
    assert (tmp_path / queue.ABROAD_NAME).read_text(encoding="utf-8").count("- Job id:") == len(order)


def test_applied_skipped_and_no_labels_are_left_out(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(id=x, company=x, visa="OPEN") for x in ("a", "s", "n", "keep")])
    events = tmp_path / "events.jsonl"
    events.write_text("\n".join(json.dumps({"ts": "t", "type": t, "job_id": i, "payload": {}})
                                for t, i in (("applied", "a"), ("skipped", "s"), ("saved", "keep"))), encoding="utf-8")
    labels = tmp_path / "labels.csv"
    labels.write_text("job_id,title,company,label,reason,labelled_at\nn,T,n,no,,2026-12-01\n", encoding="utf-8")
    q = queue.write(tmp_path, events=events, labels=labels)
    assert [i["id"] for i in q["abroad"]] == ["keep"]
    assert q["hidden"] == 3


def test_no_personal_evidence_in_the_ai_files(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(visa="OPEN")])
    queue.write(tmp_path)
    names = [i.get("name", "") for i in config.portfolio() if i.get("name")]
    text = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8") + (tmp_path / queue.JSON_NAME).read_text(encoding="utf-8")
    assert names and not any(n in text for n in names)


def test_fit_is_a_percentage_with_a_colour_from_the_config_lines():
    from jobcopilot.shortlist.rules import Rules, fit

    r = Rules(config.target_profile(), [])
    assert fit(r, 0.67)["pct"] == 67 and fit(r, 0.67)["colour"] == "green"
    assert fit(r, r.apply_min)["colour"] == "yellow"
    assert fit(r, r.review_min)["colour"] == "orange"
    assert fit(r, 0.1)["colour"] == "red"


def test_queue_shows_fit_percent_and_colour(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(visa="OPEN")])
    q = queue.write(tmp_path)
    i = q["abroad"][0]
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert f"{i['fit']['emoji']} {i['fit']['pct']}% - " in main and "% fit (" in main


def test_posting_that_rules_out_sponsorship_goes_last(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [
        job(id="no", company="N", visa_reason='DE: route; posting says "Visa sponsorship is not available"'),
        job(id="ask", company="A", description=CUSTOMER[:200]),
    ])
    q = queue.write(tmp_path)
    assert [i["id"] for i in q["abroad"]] == ["ask", "no"]     # a better fit still goes after the refusal
    assert q["abroad"][1]["eligibility"] == "refused" and q["counts"]["abroad_refused"] == 1


def test_right_to_work_answer_comes_from_the_owner_record(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(id="de", company="D"), job(id="in", company="I", country="IN"),
                                   job(id="r", company="R", country="", location_raw="Remote")])
    q = queue.write(tmp_path)
    by_id = {i["id"]: i for i in q["abroad"] + q["india"]}
    assert by_id["de"]["work_answer"] == "I will need visa sponsorship to work in Germany."
    assert by_id["in"]["work_answer"] == "Yes: I have the right to work in India without sponsorship."
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert "- Right-to-work answer: I will need visa sponsorship to work in Germany." in main
    assert "word for word" in main


def test_assumed_status_is_never_written_as_an_answer():
    from jobcopilot.shortlist.rules import Rules, assess

    r = Rules(config.target_profile(), [])
    assert assess(job(), r, "needs_sponsorship", assumed=True).work_answer == ""
    assert assess(job(), r, "unknown").work_answer == ""
    assert assess(job(country="GB"), r, "needs_sponsorship").work_answer.endswith("in the United Kingdom.")


def test_separate_market_gets_its_own_file_and_section(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(id="de", company="D"), job(id="us", company="U", country="US",
                                                                   location_raw="New York")], apart=["US"])
    monkeypatch.setattr(config, "eligibility_status", lambda: {"DE": "needs_sponsorship", "US": "needs_sponsorship",
                                                               "IN": "confirmed_right_to_work"})
    q = queue.write(tmp_path)
    assert [i["id"] for i in q["abroad"]] == ["de"] and [i["id"] for i in q["separate"]["US"]] == ["us"]
    us = (tmp_path / "apply_queue_us.md").read_text(encoding="utf-8")
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    abroad = (tmp_path / queue.ABROAD_NAME).read_text(encoding="utf-8")
    assert "Job id: `us`" in us and "Job id: `us`" not in abroad
    assert main.index("## 1.") < main.index("## 2. India") < main.index("## 3. The United States")
    assert "\u2014" not in us + main


def test_licence_evidence_is_shown_and_licensed_employers_go_first(tmp_path, monkeypatch):
    from jobcopilot.registry import sponsors as sp

    monkeypatch.setattr(config, "eligibility_apply_when_silent", lambda: True)
    monkeypatch.setattr(queue, "separate_markets", lambda: [])
    monkeypatch.setattr(config, "eligibility_status", lambda: {"GB": "needs_sponsorship", "IN": "confirmed_right_to_work"})
    jobs = [job(id="other", company="Unknown Startup", country="GB", location_raw="London"),
            job(id="lic", company="Monzo Bank", country="GB", location_raw="London")]
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")
    sp.save_snapshot(tmp_path / sp.SNAPSHOT_NAME, {"GB": {
        "register": "UK register of licensed sponsors (workers)", "source": "x", "page": sp.UK_PAGE,
        "published": "2026-12-08", "read": "2026-12-09",
        "rows": [{"name": "Monzo Bank Ltd", "town": "London", "route": "Skilled Worker"}]}})
    q = queue.write(tmp_path)
    assert [i["id"] for i in q["abroad"]] == ["lic", "other"]
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    assert 'found on the UK register of licensed sponsors (workers) as "Monzo Bank Ltd" (London, route Skilled Worker)' in main
    assert "not that it will for this role: still ask" in main and "published 2026-12-08" in main


def test_a_language_found_only_in_the_whole_posting_moves_apply_now_to_review(tmp_path, monkeypatch):
    jobs = [job(id="de", company="D", visa="OPEN"), job(id="ok", company="K", visa="OPEN"),
            job(id="in", company="I", country="IN", location_raw="Pune, India")]
    _setup(tmp_path, monkeypatch, jobs)
    q = queue.build(jobs, texts={"de": CUSTOMER + "\nFluent German required.", "ok": CUSTOMER + "\nGerman is a plus."})
    got = {i["id"]: i for i in q["abroad"]}
    assert got["ok"]["tier"] == queue.TIER_APPLY and got["de"]["tier"] == queue.TIER_ROUTE
    assert any("de required at fluent level" in g for g in got["de"]["gaps"])
    assert [i["id"] for i in q["abroad"]] == ["ok", "de"] and q["india"][0]["tier"] == queue.TIER_APPLY


def test_an_entry_level_first_family_role_leads_the_list_abroad(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [
        job(id="other", company="O", title="Junior Implementation Consultant", visa="OPEN"),
        job(id="target", company="T", title="Associate AI Deployment Strategist", visa="OPEN",
            description="Work with clients on AI deployment: build prototypes and demos and drive adoption.")])
    assert [i["id"] for i in queue.write(tmp_path)["abroad"]] == ["target", "other"]


def _today(tmp_path, monkeypatch, jobs, texts, applied=()):
    _setup(tmp_path, monkeypatch, jobs)
    monkeypatch.setattr(config, "eligibility_apply_when_silent", lambda: True)
    prefs = config.preferences()
    prefs = {**prefs, "apply_queue": {**prefs["apply_queue"], "applied_employers": list(applied)}}
    monkeypatch.setattr(config, "preferences", lambda: prefs)
    (tmp_path / queue.TEXTS_NAME).write_text("\n".join(json.dumps({"id": k, "text": v}) for k, v in texts.items()), encoding="utf-8")
    q = queue.write(tmp_path, today="2026-12-30")
    return q, (tmp_path / queue.TODAY_NAME).read_text(encoding="utf-8")


def test_the_short_list_holds_only_jobs_ready_to_apply_to(tmp_path, monkeypatch):
    ids = {"good": "", "india": "", "old": "\n- 4+ years in consulting", "coder": "\nComputer Science degree, strong Python, TypeScript, ship code.",
           "refuse": "\nBased in Germany with the right to work here.", "applied": ""}
    jobs = [job(id=k, company="Example Robotics SE" if k == "applied" else k, country="IN" if k == "india" else "DE") for k in ids]
    jobs.append(job(id="cut", company="cut", description=CUSTOMER))
    texts = {k: CUSTOMER + v + "\nEND OF POSTING " + k for k, v in ids.items()}
    texts.pop("cut", None)
    q, text = _today(tmp_path, monkeypatch, jobs, texts, applied=["Example Robotics"])
    listed = {m: [i["id"] for i in x] for m, x in queue.today_jobs(
        {**q, "abroad": [i for i in q["abroad"] if i["id"] != "cut"]}, 10).items()}
    assert listed == {"Europe": ["good"], "India": ["india"]}
    assert "END OF POSTING good" in text and "END OF POSTING india" in text
    assert "Never submit an application" in text and "\u2014" not in text
    refused = next(i for i in q["abroad"] if i["id"] == "refuse")
    assert refused["posting_refuses"] and refused["class"] == "REVIEW / CLARIFY"
    assert {"old", "coder", "applied"} <= {i["id"] for i in q["abroad"]}     # still in the long list


def test_the_short_list_takes_target_titles_first_and_two_per_employer(tmp_path, monkeypatch):
    early = "\n- 1-2 years in consulting"
    jobs = [job(id="ba", company="B", title="Junior Business Analyst")] + [
        job(id=f"t{n}", company="T GmbH", title=t) for n, t in enumerate(("Solutions Consultant", "Implementation Consultant", "Deployment Strategist"))]
    q, _ = _today(tmp_path, monkeypatch, jobs, {j["id"]: CUSTOMER + early for j in jobs})
    ids = [i["id"] for i in queue.today_jobs(q, 10)["Europe"]]
    assert len(ids) == 3 and ids[-1] == "ba"
