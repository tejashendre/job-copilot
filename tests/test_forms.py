"""Form pre-read and knockout detection (slice 3.3). Offline."""

import json
from pathlib import Path

import httpx
import respx

from jobcopilot.match import forms
from jobcopilot.models import Job

PAYLOAD = {
    "questions": [
        {"label": "First Name", "required": True, "fields": [{"name": "first_name", "type": "input_text"}]},
        {"label": "Are you legally authorized to work in the Netherlands?", "required": True,
         "fields": [{"name": "q1", "type": "multi_value_single_select"}]},
        {"label": "Will you now or in the future require visa sponsorship?", "required": False,
         "fields": [{"name": "q2", "type": "multi_value_single_select"}]},
    ],
    "location_questions": [{"label": "", "required": False, "fields": []}],
}


def job(visa="OPEN", ats="greenhouse"):
    return Job(id="1", ats=ats, board="acme", external_id="99", company="Acme", title="AE", url="u", visa=visa, visa_reason="route exists")


def test_parse_and_knockouts():
    qs = forms.parse_greenhouse(PAYLOAD)
    assert [q["label"] for q in qs][0] == "First Name" and len(qs) == 3
    assert forms.knockouts(qs) == ["Are you legally authorized to work in the Netherlands?"]  # optional one ignored


def test_open_capped_to_check_closed_stays():
    qs = forms.parse_greenhouse(PAYLOAD)
    j = forms.apply_knockout(job("OPEN"), qs)
    assert j.visa == "CHECK" and "authorized" in j.knockout_question and "form asks" in j.visa_reason
    assert forms.apply_knockout(job("CLOSED"), qs).visa == "CLOSED"


def test_no_knockout_leaves_job_alone():
    j = forms.apply_knockout(job("OPEN"), [{"label": "First Name", "required": True, "kind": ""}])
    assert j.visa == "OPEN" and j.knockout_question == ""


@respx.mock
def test_read_form_fetches_questions_and_survives_errors():
    url = forms.GREENHOUSE_URL.format(board="acme", external_id="99")
    respx.get(url).mock(return_value=httpx.Response(200, json=PAYLOAD))
    with httpx.Client() as c:
        assert len(forms.read_form(job(), c)) == 3
        assert forms.read_form(job(ats="lever"), c) is None
    respx.get(url).mock(return_value=httpx.Response(500))
    with httpx.Client() as c:
        assert forms.read_form(job(), c) is None


# ---------------------------------------------------------------- Ashby (real saved response)
ASHBY = json.loads((Path(__file__).parent / "fixtures" / "ats" / "ashby_form_notion.json").read_text())


def test_parse_ashby_real_form():
    qs = forms.parse_ashby(ASHBY)
    assert len(qs) == 10 and qs[0] == {"label": "Full Name", "required": True, "kind": "String"}
    found = forms.knockouts(qs)
    assert found == ["Will you now or in the future require Notion to sponsor an immigration case in order to employ you?"]
    assert forms.apply_knockout(job(ats="ashby"), qs).visa == "CHECK"


@respx.mock
def test_read_form_ashby():
    route = respx.post(forms.ASHBY_URL).mock(return_value=httpx.Response(200, json=ASHBY))
    with httpx.Client() as c:
        qs = forms.read_form(job(ats="ashby"), c)
    sent = json.loads(route.calls[0].request.content)
    assert sent["variables"] == {"organizationHostedJobsPageName": "acme", "jobPostingId": "99"}
    assert len(qs) == 10


@respx.mock
def test_read_form_ashby_missing_posting_is_none():
    respx.post(forms.ASHBY_URL).mock(return_value=httpx.Response(200, json={"data": {"jobPosting": None}}))
    with httpx.Client() as c:
        assert forms.read_form(job(ats="ashby"), c) is None
    respx.post(forms.ASHBY_URL).mock(return_value=httpx.Response(429))
    with httpx.Client() as c:
        assert forms.read_form(job(ats="ashby"), c) is None
