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


def _setup(tmp_path, monkeypatch, jobs):
    monkeypatch.setattr(config, "eligibility_status", lambda: {"DE": "needs_sponsorship", "IN": "confirmed_right_to_work"})
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs), encoding="utf-8")


def test_tiers_follow_eligibility_and_unrouted_reviews_are_only_counted(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [
        job(id="in", company="A", country="IN", location_raw="Pune, India"),
        job(id="open", company="B", visa="OPEN"),
        job(id="check", company="C"),
    ])
    q = queue.write(tmp_path, today="2026-12-08")
    tiers = {i["id"]: i["tier"] for i in q["items"]}
    assert "check" not in tiers                      # sponsorship needed and no route shown
    assert q["review_unconfirmed"] == 1
    assert tiers["in"] in (queue.TIER_APPLY, queue.TIER_ELIGIBLE)
    assert tiers["open"] in (queue.TIER_APPLY, queue.TIER_ROUTE)
    main = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8")
    review = (tmp_path / queue.REVIEW_NAME).read_text(encoding="utf-8")
    assert "\u2014" not in main + review + (tmp_path / queue.JSON_NAME).read_text(encoding="utf-8")
    assert "Never submit an application" in main and "https://example.com/j1" in main


def test_applied_skipped_and_no_labels_are_left_out(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(id=x, company=x, visa="OPEN") for x in ("a", "s", "n", "keep")])
    events = tmp_path / "events.jsonl"
    events.write_text("\n".join(json.dumps({"ts": "t", "type": t, "job_id": i, "payload": {}})
                                for t, i in (("applied", "a"), ("skipped", "s"), ("saved", "keep"))), encoding="utf-8")
    labels = tmp_path / "labels.csv"
    labels.write_text("job_id,title,company,label,reason,labelled_at\nn,T,n,no,,2026-12-01\n", encoding="utf-8")
    q = queue.write(tmp_path, events=events, labels=labels)
    assert [i["id"] for i in q["items"]] == ["keep"]
    assert q["hidden"] == 3


def test_no_personal_evidence_in_the_ai_files(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [job(visa="OPEN")])
    queue.write(tmp_path)
    names = [i.get("name", "") for i in config.portfolio() if i.get("name")]
    text = (tmp_path / queue.QUEUE_NAME).read_text(encoding="utf-8") + (tmp_path / queue.JSON_NAME).read_text(encoding="utf-8")
    assert names and not any(n in text for n in names)
