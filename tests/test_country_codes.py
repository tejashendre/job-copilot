"""Two-letter location suffixes: real cases from the slice 1.9 run, plus the collisions."""

import pytest

from jobcopilot.collect.common import country_iso
from jobcopilot.enrich.location import location_to_country
from jobcopilot.enrich.seniority import seniority_from_title


@pytest.mark.parametrize("location, iso", [
    ("New York, NY", "US"),          # was "NY"
    ("London, UK", "GB"),            # was "UK"
    ("Atlanta, GA", "US"),           # state, not Gabon
    ("Wilmington, DE", "US"),        # Delaware, not Germany
    ("Berlin, DE", "DE"),            # a known city resolves by name first
    ("Toronto, ON", "CA"),           # Ontario
    ("San Francisco, CA", "US"),     # known city: California, not Canada
    ("Paris, France", "FR"),
    ("Amsterdam", "NL"),
    ("DE", "DE"),                    # a bare code is a country
    ("UK", "GB"),
    ("Remote, EU", ""),              # EU is not a country
    ("Springfield, ZZ", ""),         # not a code at all
    ("", ""),
])
def test_location_to_country(location, iso):
    assert location_to_country(location) == iso


def test_country_iso_only_returns_real_codes():
    assert country_iso("uk") == "GB"
    assert country_iso("FR") == "FR"
    assert country_iso("NY") == ""
    assert country_iso("ZZ") == ""


@pytest.mark.parametrize("title, level", [
    ("Account Executive, Early Stage", ""),
    ("Growth-Stage Sales Lead", "senior"),
    ("Stage Manager", ""),
    ("Stage - Business Developer (H/F)", "intern"),
    ("Stagiaire Marketing", "intern"),
    ("Data Analyst Intern", "intern"),
])
def test_early_stage_is_not_an_internship(title, level):
    assert seniority_from_title(title) == level
