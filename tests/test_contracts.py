from jobcopilot import config
from jobcopilot.models import Job, job_id


def test_job_id_is_stable_and_case_insensitive_on_board():
    assert job_id("greenhouse", "Datadog", "8257324") == job_id("greenhouse", "datadog", "8257324")
    assert len(job_id("lever", "malt", "abc")) == 16


def test_job_round_trips_and_ignores_unknown_fields():
    job = Job(id="x", ats="ashby", board="mistral.ai", external_id="1", company="Mistral AI",
              title="AI Deployment Strategist", url="https://jobs.ashbyhq.com/mistral.ai/1")
    data = job.to_dict() | {"field_from_a_future_version": 1}
    assert Job.from_dict(data) == job


def test_config_loads_and_every_visa_rule_is_complete():
    prefs = config.preferences()
    assert "IN" not in prefs["markets"]["switched_off"] and "IN" in prefs["markets"]["india"]
    assert "FR" in prefs["markets"]["europe"]
    for rule in config.visa_rules():
        assert rule["status"] in {"verified", "verify", "unverified"}
        if rule["threshold_eur_year"] is not None:
            assert rule["source"], f"{rule['country']} has a threshold without a source"


def test_soft_requirements_are_never_hard_exclusions():
    exclusions = config.preferences()["hard_exclusions"]
    for soft in ("years_of_experience", "degree", "preferred_qualifications", "tools"):
        assert soft not in exclusions


def test_every_market_code_is_a_two_letter_string():
    # YAML 1.1 reads bare NO, ON, OFF, YES as booleans. Norway is "NO".
    for group, codes in config.preferences()["markets"].items():
        for code in codes:
            assert isinstance(code, str) and len(code) == 2, f"{group}: {code!r}"
