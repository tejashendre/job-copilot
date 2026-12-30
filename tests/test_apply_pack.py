"""The application pack: drafts from the owner's own files only. No invented employer fact, no unverified
evidence, and no work-authorisation answer unless the status is confirmed for that country."""

import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from jobcopilot import config  # noqa: E402
from jobcopilot.apply import pack as ap  # noqa: E402
from jobcopilot.models import Job  # noqa: E402
from jobcopilot.shortlist.rules import Rules, assess  # noqa: E402
from jobcopilot.site.app import create_app  # noqa: E402

AUTH = ("tej", "pw")
DUTIES = ("You will run customer discovery with stakeholders, scope AI prototypes and demos, integrate them "
          "with APIs, drive adoption and measure the business value (ROI).")
QUESTIONS = [{"label": "Are you legally authorised to work in Germany?", "required": True},
             {"label": "Will you now or in the future require sponsorship?", "required": True},
             {"label": "What is your notice period?", "required": True},
             {"label": "Why do you want to work here?", "required": True}]


@pytest.fixture(scope="module")
def rules():
    return Rules(config.target_profile(), config.portfolio())


def job(**kw):
    base = {"id": "j1", "title": "Implementation Consultant", "company": "Acme", "country": "DE", "visa": "OPEN",
            "description": DUTIES, "url": "https://example.com/j1", "location_raw": "Berlin"}
    base.update(kw)
    return base


def build(rules, status="unknown", questions=QUESTIONS, **kw):
    j = job(**kw)
    return ap.build(j, assess(j, rules, status), rules, questions=questions, owner_status=status)


def test_profile_points_are_quoted_as_written_and_only_from_proven_and_transferable(rules):
    text = (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    points = ap.profile_points(text)
    assert len(points) >= 8 and all(p in flat for p in points)          # joined lines, no word changed
    assert not any("French for client-facing" in p for p in points)      # "Building" is not evidence
    assert not any("Customer implementation and onboarding; client" in p for p in points)   # nor direction ideas
    pack = build(rules)
    assert pack.cv_points and all(p in points for p in pack.cv_points) and len(pack.cv_points) <= 4


def test_every_statement_fact_is_in_the_capability_profile(rules):
    """The cover note may only say what the profile says: numbers and dates are checked word for word."""
    import re
    text = (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
    for item in config.portfolio():
        statement = item.get("statement") or ""
        if item.get("evidence_type") == "unverified":
            assert statement == ""
            continue
        for number in re.findall(r"\d[\d,]*", statement):
            assert number in text, (item["id"], number)


def test_cover_note_leaves_the_employer_line_to_the_owner_and_uses_verified_evidence_only(rules, monkeypatch):
    monkeypatch.setattr(config, "answers", lambda: {"applicant": {}, "standard_answers": [
        {"id": "notice_period", "match": ["notice period"], "answer": ""}]})   # an owner who has filled nothing in
    pack = build(rules, description=DUTIES + " Automate workflows with n8n and build video prototypes.")
    note = pack.cover_note
    assert note.startswith("Dear Acme team,") and "Implementation Consultant" in note
    assert ap.OWN in note and "[Your name]" in note
    assert "n8n" not in note and "Video" not in note                    # unverified items are never written about
    assert all(s["type"] != "unverified" and s["text"] in note for s in pack.statements)
    assert 1 <= len(pack.statements) <= 2
    assert "visa" not in note.lower() and "sponsor" not in note.lower() and "authori" not in note.lower()
    assert "\u2014" not in note


def test_right_to_work_is_never_answered_for_an_unknown_market(rules):
    pack = build(rules, status="unknown")
    asked = [q for q in pack.questions if "authorised" in q["label"] or "sponsorship" in q["label"]]
    assert len(asked) == 2
    for q in asked:
        assert q["source"] == "no answer written" and q["answer"].startswith("Not recorded")
        assert "Yes" not in q["answer"]
    assert any("right to work in DE is not confirmed" in c for c in pack.checks)


def test_the_cautious_assumption_is_not_a_confirmed_status(rules, monkeypatch):
    monkeypatch.setattr(config, "eligibility_status", lambda: {})   # every market unknown
    # the shortlist assumes "needs a route" for unknown markets; the pack must still write no answer
    assert config.eligibility_assumption() == "needs_sponsorship"
    assert config.eligibility_status().get("DE", "unknown") == "unknown"
    j = job()
    pack = ap.build(j, assess(j, rules, "needs_sponsorship", assumed=True), rules, questions=QUESTIONS,
                    owner_status=config.eligibility_status().get("DE", "unknown"))
    assert all(q["source"] == "no answer written" for q in pack.questions if "sponsorship" in q["label"])


@pytest.mark.parametrize("status, words", [("confirmed_right_to_work", "without sponsorship"),
                                           ("needs_sponsorship", "I will need visa sponsorship")])
def test_a_confirmed_status_is_copied_and_nothing_else(rules, status, words):
    pack = build(rules, status=status)
    for q in pack.questions[:2]:
        assert words in q["answer"] and "DE" in q["answer"] and q["source"] == "config/eligibility.yaml"


def test_standard_answers_are_copied_from_the_owners_file_and_empty_ones_say_so(rules, monkeypatch):
    monkeypatch.setattr(config, "answers", lambda: {"applicant": {}, "standard_answers": [
        {"id": "notice_period", "match": ["notice period"], "answer": ""}]})   # an owner who has filled nothing in
    pack = build(rules)
    notice = next(q for q in pack.questions if "notice" in q["label"])
    assert notice["source"] == "not filled in" and "answer yourself" in notice["answer"]
    why = next(q for q in pack.questions if q["label"].startswith("Why"))
    assert why["answer"] == ""                                           # an open question is the owner's to write
    monkeypatch.setattr(config, "answers", lambda: {"applicant": {"name": "T. Tester"}, "standard_answers": [
        {"id": "notice_period", "match": ["notice period"], "answer": "One month"}]})
    pack = build(rules)
    notice = next(q for q in pack.questions if "notice" in q["label"])
    assert (notice["answer"], notice["source"]) == ("One month", "config/answers.yaml")
    assert pack.cover_note.rstrip().endswith("T. Tester")


def test_no_questions_known_and_text_export(rules):
    pack = ap.build(job(), assess(job(), rules, "unknown"), rules, questions=None, form_note="Open the posting.")
    assert pack.questions == []
    text = ap.as_text(pack)
    assert "COVER NOTE DRAFT" in text and "Open the posting." in text and "BEFORE YOU SEND" in text
    assert "\u2014" not in text


# The page.

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBCOPILOT_SITE_USER", "tej")
    monkeypatch.setenv("JOBCOPILOT_SITE_PASSWORD", "pw")
    monkeypatch.setattr(config, "eligibility_status", lambda: {})   # every market unknown: nothing is answered
    monkeypatch.setenv("JOBCOPILOT_EVENTS_PATH", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("JOBCOPILOT_LABELS_PATH", str(tmp_path / "labels.csv"))
    jobs = [Job(id="wd", ats="workday", board="acme", external_id="1", company="Acme", title="Implementation Consultant",
                url="https://x/wd", visa="OPEN", s0_pass=True, country="DE", location_raw="Berlin", description=DUTIES),
            Job(id="gh", ats="greenhouse", board="acme", external_id="2", company="Beta", title="Onboarding Specialist",
                url="https://x/gh", visa="CHECK", s0_pass=True, country="FR", location_raw="Paris", description=DUTIES)]
    (tmp_path / "jobs_live.jsonl").write_text("\n".join(json.dumps(j.to_dict()) for j in jobs), encoding="utf-8")
    (tmp_path / "forms.jsonl").write_text(json.dumps({"id": "gh", "questions": QUESTIONS}) + "\n", encoding="utf-8")
    c = TestClient(create_app(tmp_path))
    c.events = tmp_path / "events.jsonl"
    return c


def test_pack_page_needs_login_and_shows_every_step(client):
    assert client.get("/jobs/gh/pack").status_code == 401
    assert client.get("/jobs/nope/pack", auth=AUTH).status_code == 404
    html = client.get("/jobs/gh/pack", auth=AUTH).text
    for part in ("Settle these first", "Lead your CV with these points", "Cover note draft", "What the form asks",
                 "Apply, then record it", "Dear Beta team,", "Are you legally authorised to work in Germany?",
                 "Not recorded. Answer this yourself", 'href="https://x/gh"', "Nothing on this page is sent"):
        assert part in html, part
    assert "\u2014" not in html


def test_a_form_that_cannot_be_read_says_so_without_calling_out(client):
    html = client.get("/jobs/wd/pack", auth=AUTH).text        # Workday: not a readable form, so no request is made
    assert "cannot be read in advance" in html


def test_shortlist_links_to_the_pack_and_applying_from_it_records_the_evidence(client):
    assert "/jobs/gh/pack?back=" in client.get("/shortlist", auth=AUTH).text
    r = client.post("/jobs/gh/apply", data={"back": "/applied", "via": "pack",
                                            "evidence": ["Northwind SE partner consulting", "Independent advisory practice"]},
                    auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/applied"
    event = json.loads(client.events.read_text(encoding="utf-8").strip().split("\n")[-1])
    assert event["type"] == "applied" and event["payload"]["pack"] == ["Northwind SE partner consulting", "Independent advisory practice"]
    assert "Onboarding Specialist" in client.get("/applied", auth=AUTH).text
    assert "marked this job as <strong>applied" in client.get("/jobs/gh/pack", auth=AUTH).text


def test_one_click_pdf_uses_job_without_form_lookup(client, monkeypatch, tmp_path):
    from jobcopilot.apply import resume
    from jobcopilot.match import forms

    (tmp_path / "forms.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(resume, "can_compile", lambda: True)
    monkeypatch.setattr(forms, "read_form", lambda *args: pytest.fail("unexpected form lookup"))
    assert '/jobs/gh/resume.pdf' in client.get("/shortlist", auth=AUTH).text
    assert client.get("/jobs/gh/resume.pdf").status_code == 401
    assert client.get("/jobs/missing/resume.pdf", auth=AUTH).status_code == 404

    def compile_pdf(source, folder):
        assert "Solutions" in source
        pdf = folder / "Resume.pdf"
        pdf.write_bytes(b"%PDF-test")
        return pdf, 1, ""

    monkeypatch.setattr(resume.shutil, "which", lambda name: "pdflatex")
    monkeypatch.setattr(resume, "compile_pdf", compile_pdf)
    response = client.get("/jobs/gh/resume.pdf", auth=AUTH)
    assert response.content == b"%PDF-test"
    assert "Beta" in response.headers["content-disposition"]
    assert "no-store" in response.headers["cache-control"]
    assert not client.events.exists()

    monkeypatch.setattr(resume, "compile_pdf", lambda source, folder: (None, None, "internal error"))
    assert client.get("/jobs/gh/resume.pdf", auth=AUTH).status_code == 503


def test_real_workday_pdf_download(client):
    from jobcopilot.apply import resume

    if not resume.can_compile():
        pytest.skip("needs pdflatex")
    response = client.get("/jobs/wd/resume.pdf", auth=AUTH)
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert "Resume_Acme_Implementation_Consultant.pdf" in response.headers["content-disposition"]


def test_pack_downloads_as_text(client):
    r = client.get("/jobs/gh/pack.txt", auth=AUTH)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "COVER NOTE DRAFT" in r.text and "FORM QUESTIONS" in r.text


def test_pack_page_offers_a_resume_tailored_to_the_job(client):
    html = client.get("/jobs/gh/pack", auth=AUTH).text
    assert "Resume for this job:" in html and "/jobs/gh/resume.tex" in html
    r = client.get("/jobs/gh/resume.tex", auth=AUTH)
    assert r.status_code == 200 and r.text.startswith("%") and r"\begin{document}" in r.text
    assert "Solutions and Implementation Consulting" in r.text.replace(r"\&", "&")   # "Onboarding Specialist"
    assert client.get("/jobs/gh/resume.tex").status_code == 401
