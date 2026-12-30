"""Referral and warm-path finder: the owner's own contacts and shared backgrounds only. No invented person,
no name in the decision log, nothing sent."""

import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot import config  # noqa: E402
from jobcopilot.models import Job  # noqa: E402
from jobcopilot.reach import paths  # noqa: E402
from jobcopilot.site import store  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

AUTH = ("tej", "pw")
EXPORT = """Notes:
"When exporting your connection data, you may notice that some of the email addresses are missing."

First Name,Last Name,URL,Email Address,Company,Position,Connected On
Ada,Lovelace,https://www.linkedin.com/in/ada,ada@example.com,Acme GmbH,Talent Acquisition Partner,01 Mar 2024
Grace,Hopper,https://www.linkedin.com/in/grace,,"Acme, Inc.",Implementation Consultant,12 Jan 2023
Alan,Turing,https://www.linkedin.com/in/alan,,Acme Robotics,Engineer,02 Feb 2022
Edsger,Dijkstra,https://www.linkedin.com/in/edsger,,Other Co,Analyst,03 Mar 2021
No,Company,https://www.linkedin.com/in/none,,,Student,04 Apr 2020
"""
JOB = {"id": "j1", "title": "Implementation Consultant", "company": "Acme", "url": "https://example.com/j1"}
BACKGROUNDS = [{"name": "Example Business School", "kind": "school"}, {"name": "Northwind", "kind": "employer"}, {"name": "Acme", "kind": "employer"}]


def test_company_names_match_across_legal_forms_and_punctuation():
    assert paths.company_key("Acme GmbH") == paths.company_key("ACME, Inc.") == paths.company_key("The Acme Group") == "acme"
    assert paths.company_key("Ernst & Young") == "ernst and young"
    assert paths.company_key("SE") == "se" and paths.company_key("") == ""   # a name is never reduced to nothing


def test_export_is_parsed_without_emails_and_matched_to_the_employer():
    contacts = paths.parse_contacts(EXPORT)
    assert [c.name for c in contacts] == ["Ada Lovelace", "Grace Hopper", "Alan Turing", "Edsger Dijkstra"]
    assert "example.com" not in paths.to_csv(contacts) and "ada@" not in paths.to_csv(contacts)
    assert paths.parse_contacts(paths.to_csv(contacts)) == contacts          # the stored form reads back the same
    direct, related = paths.find("Acme", paths.index(contacts), JOB["title"])
    # same team first (shares a title word), then the person who hires; a longer company name is only "related"
    assert [c.name for c in direct] == ["Grace Hopper", "Ada Lovelace"] and [c.name for c in related] == ["Alan Turing"]
    assert paths.find("Unknown Ltd", paths.index(contacts)) == ([], [])
    assert paths.parse_contacts("just some text") == []


def test_searches_are_links_only_and_the_draft_invents_nothing():
    p = paths.build(JOB, paths.index(paths.parse_contacts(EXPORT)), BACKGROUNDS,
                    statement="At Northwind I ran partner onboarding.", owner_name="the owner")
    labels = [s["label"] for s in p.searches]
    assert labels == ["People at Acme who studied at Example Business School", "People at Acme who worked at Northwind",
                      "Recruiters and talent partners at Acme"]              # the employer itself is not a background
    assert all(s["url"].startswith("https://www.linkedin.com/search/results/people/?keywords=") for s in p.searches)
    assert p.ask.startswith("Hi Grace,") and paths.OWN in p.ask and "At Northwind I ran partner onboarding." in p.ask
    assert "Implementation Consultant role at Acme (https://example.com/j1)" in p.ask and p.ask.rstrip().endswith("the owner")
    cold = paths.build(dict(JOB, company="Nobody Known"), {}, [], owner_name="")
    assert cold.ask.startswith("Hi [first name],") and "[Your name]" in cold.ask and not cold.warm
    assert chr(0x2014) not in p.ask + cold.ask


def test_shipped_network_config_lists_only_the_backgrounds_named_in_the_architecture():
    names = [b["name"] for b in config.network()["shared_backgrounds"]]
    assert names == ["Example Business School", "Northwind Retail", "Contoso Research"]
    assert "contacts.csv" in (config.ROOT / ".gitignore").read_text(encoding="utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "state" / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "state" / "labels.csv"))
    monkeypatch.delenv("JOBCOPILOT_CONTACTS_PATH", raising=False)
    duties = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
              "with APIs, drive adoption and measure the business value (ROI).")
    jobs = [Job(id="j1", ats="greenhouse", board="acme", external_id="1", title="Implementation Consultant", company="Acme",
                url="https://example.com/j1", description=duties, country="DE", s0_pass=True, visa="OPEN",
                first_seen="2026-11-15T00:00:00+00:00", s1_score=0.5)]
    (tmp_path / "site_jobs.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    c = TestClient(create_app(tmp_path))
    c.state_dir = tmp_path / "state"
    return c


def _post(client, url, **form):
    from urllib.parse import urlencode
    return client.post(url, auth=AUTH, content=urlencode(form), follow_redirects=False,
                       headers={"content-type": "application/x-www-form-urlencoded"})


def test_network_page_needs_login_and_explains_itself_before_contacts_exist(client):
    assert client.get("/network").status_code == 401
    page = client.get("/network", auth=AUTH).text
    assert "Your contacts are not loaded yet" in page and "Nothing is sent" in page
    pack = client.get("/jobs/j1/pack", auth=AUTH).text
    assert "Find a warm path first" in pack and "People at Acme who studied at Example Business School" in pack and "Hi [first name]," in pack


def test_pasted_contacts_show_warm_paths_and_outreach_is_logged_without_a_name(client):
    assert _post(client, "/network/contacts", export="nothing useful").headers["location"] == "/network?saved=none"
    assert _post(client, "/network/contacts", export=EXPORT).headers["location"] == "/network?saved=4"
    stored = (client.state_dir / "contacts.csv").read_text(encoding="utf-8")
    assert "Ada Lovelace" in stored and "ada@example.com" not in stored      # next to events.jsonl, no e-mail kept
    page = client.get("/network", auth=AUTH).text
    assert "you know 2 people here" in page and "Grace Hopper" in page and "Edsger Dijkstra" not in page
    assert "Implementation Consultant</a>" in page
    pack = client.get("/jobs/j1/pack", auth=AUTH).text
    assert "You know 2 people at Acme" in pack and "Hi Grace," in pack and "Alan Turing at Acme Robotics" in pack
    assert "you know 2 people here" in client.get("/shortlist?market=all&show=review", auth=AUTH).text \
        or "you know 2 people here" in client.get("/shortlist?market=all", auth=AUTH).text \
        or "you know 2 people here" in client.get("/shortlist?market=all&show=stretch", auth=AUTH).text
    assert _post(client, "/jobs/j1/reached", path="bribe").status_code == 422
    assert _post(client, "/jobs/zzz/reached", path="direct").status_code == 404
    assert _post(client, "/jobs/j1/reached", path="direct").status_code == 303
    event = store.read_events(store.events_path())[-1]
    assert event["type"] == "contacted" and event["payload"] == {"title": "Implementation Consultant", "company": "Acme", "path": "direct"}
    assert "Grace" not in json.dumps(event) and "Ada" not in json.dumps(event)
    log = client.get("/network", auth=AUTH).text
    assert "through someone you know" in log and "follow up on day 5" in log
    assert _post(client, "/network/contacts", remove="1").headers["location"] == "/network?saved=removed"
    assert not (client.state_dir / "contacts.csv").exists()
    assert "Your contacts are not loaded yet" in client.get("/network", auth=AUTH).text
